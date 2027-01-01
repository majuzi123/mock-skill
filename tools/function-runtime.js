'use strict';

// Keep request history per scenario, independently of final-state image deduplication.
const path = require('path');
const { isDeepStrictEqual } = require('node:util');
const { submitEdit } = require('./edit-form');

function matches(endpoint, key) {
  // "GET ./mock/user.json" is a relative request for a static file
  const [verb, url] = endpoint.replace(/ \.\//, ' /').split(' ');
  const [method, actual] = key.split(' ');
  if (!url || verb !== method || !url.startsWith('/')) return false;
  const parts = url.split('/').filter(Boolean);
  const suffix = actual.split('/').filter(Boolean).slice(-parts.length);
  return parts.length === suffix.length && parts.every((s, i) => /^\{[^}]*\}$/.test(s) || s === suffix[i]);
}

// A cache-busting timestamp may change on each GET. Never use this relaxed
// comparison to decide if two writes were identical.
function retryUrl(req) {
  const url = new URL(req.url());
  if (req.method() === 'GET' && url.searchParams.getAll('_t').length === 1 &&
      /^\d{13}$/.test(url.searchParams.get('_t'))) url.searchParams.set('_t', 'timestamp');
  return url.href;
}

// Evaluated in Chromium. Compare visible error lines with the successful query so
// unrelated static text such as "错误日志" does not count as failure feedback.
function feedbackInPage() {
  const alerts = document.querySelectorAll('[role="alert"],[aria-live],.el-message,.el-notification,.ant-message-notice,.ant-notification-notice,.t-message,.vxe-modal--content');
  const visible = (el) => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const lines = document.body.innerText.split(/\n/).map((v) => v.trim()).filter((v) =>
    /失败|错误|异常|出错|重试|超时|无法加载|未能|error|failed|retry|try again|timed? out|unavailable/i.test(v));
  return [...new Set([...lines, ...[...alerts].filter(visible).map((el) => el.innerText.trim()).filter(Boolean)])];
}

function resultBusyInPage() {
  const busy = '.el-loading-mask,.ant-spin-spinning,.vxe-grid.is--loading,.t-loading__parent .t-loading,[aria-busy=true]';
  return [...document.querySelectorAll(busy)].some((el) => el.getClientRects().length &&
    getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).opacity !== '0');
}

async function clickGuard(page, action, transition = false) {
  const selector = action.click.replaceAll(':not([disabled]):not(.is-disabled):not([aria-disabled="true"])', '');
  let button = page.locator(selector + ' >> visible=true');
  const count = await button.count();
  if (!count || (count !== 1 && !action.repeatedBlock)) return;
  if (count > 1) button = button.first();
  return button.evaluate((el, transition) => {
    if (el.matches(':disabled,[aria-disabled=true],.is-disabled')) return 'disabled';
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (hit?.closest('.el-loading-mask,.ant-spin-spinning,.vxe-grid.is--loading,[aria-busy=true]') && !el.contains(hit))
      return 'loading-mask';
    if (transition) {
      if (el.matches('.ant-btn-loading,.is-loading') && getComputedStyle(el).pointerEvents === 'none')
        return 'loading-mask';
      const dialog = hit?.closest('[role=dialog],dialog,.el-overlay,.ant-modal-wrap,.ant-modal-mask,.ant-drawer');
      if (dialog && !dialog.contains(el)) return 'dialog';
    }
    return null;
  }, transition);
}

const GUARD_CODES = {
  disabled: 'stable-disabled',
  'loading-mask': 'loading-mask',
  dialog: 'dialog-occluded',
  disappeared: 'button-disappeared',
  hidden: 'selector-hidden',
  'page-navigated': 'page-navigated',
  'selector-missing': 'selector-missing',
  'selector-invalid': 'selector-missing',
  'ambiguous-selector': 'selector-ambiguous',
  'click-timeout': 'click-timeout',
};
const OPERATION_GUARD_KINDS = new Set(['disabled', 'loading-mask', 'dialog', 'disappeared']);
const OPERATION_FAILURE_CODES = new Set(['stable-disabled', 'loading-mask', 'dialog-occluded', 'button-disappeared']);

async function inspectTargetSelector(page, raw, repeatedBlock, transition) {
  const selector = raw.replaceAll(':not([disabled]):not(.is-disabled):not([aria-disabled="true"])', '');
  let all = null;
  try { all = page.locator(selector); } catch (error) {
    return { kind: 'selector-invalid', detail: String(error).split('\n')[0].slice(0, 160) };
  }
  let count = 0, visible = 0;
  try { count = await all.count(); } catch { count = 0; }
  if (!count) return { kind: 'selector-missing', detail: `selector matched 0 elements: ${selector}` };
  try {
    const shown = page.locator(selector + ' >> visible=true');
    visible = await shown.count();
    if (visible > 1 && !repeatedBlock)
      return { kind: 'ambiguous-selector', detail: `selector matched ${visible} visible elements: ${selector}` };
    if (visible === 0) return { kind: 'hidden', detail: `selector matched ${count} hidden elements: ${selector}` };
    const kind = await clickGuard(page, { click: selector, repeatedBlock }, transition);
    if (kind) return { kind, detail: `control remained ${kind}: ${selector}` };
  } catch (error) {
    return { kind: 'action-failed', detail: String(error).split('\n')[0].slice(0, 160) };
  }
  return null;
}

// Return a stable, machine-readable reason without clicking anything. A text
// fallback is used only when the primary selector has no visible match and the
// fallback itself is one visible control. A disabled or ambiguous primary never
// falls through to another button.
async function targetState(page, action, transition = false) {
  const raw = action?.click;
  if (!raw || typeof raw !== 'string') return { kind: 'selector-invalid', detail: 'missing click selector' };
  const primary = await inspectTargetSelector(page, raw, !!action.repeatedBlock, transition);
  if (!primary) return null;
  const fallbackEligible = primary.kind === 'selector-missing' || primary.kind === 'hidden';
  if (fallbackEligible && typeof action.or === 'string' && action.or.trim()) {
    const fallback = await inspectTargetSelector(page, action.or, false, transition);
    if (!fallback) return null;
    if (fallback.kind !== 'selector-missing' && fallback.kind !== 'hidden') return fallback;
    return {
      kind: action.follow ? 'disappeared' : primary.kind,
      detail: `${primary.detail}; fallback: ${fallback.detail}`,
    };
  }
  if (primary.kind === 'selector-missing' || primary.kind === 'hidden')
    return { ...primary, kind: action.follow ? 'disappeared' : primary.kind };
  return primary;
}

function guardRecord(kind, confirmedMs, action, detail, extra = {}) {
  const code = GUARD_CODES[kind] || 'operation-restricted';
  return {
    kind,
    code,
    category: OPERATION_FAILURE_CODES.has(code) ? 'operation-restricted' : 'action-failure',
    confirmedMs,
    detail: detail || (action?.click ? `${kind}: ${action.click}` : kind),
    ...extra,
  };
}

function replay(scenario, seeds) {
  let step = -1;
  let previousFeedback = [];
  let initiallyBusy, failureWindow;
  const requests = [];
  const tracked = new WeakMap();
  // Exact equality stays in this replay. Never persist query values or bodies.
  const previous = new Map();
  const completed = new Map();
  const writes = new Map();
  let clock, confirmation, refresh;
  const finished = (req) => {
    const ev = tracked.get(req);
    if (ev) {
      ev.finishedAtStep = step;
      completed.set(ev, clock());
    }
  };
  const blocked = [];
  const backgroundRequests = [];
  const actionFailures = [];
  const checkpoints = [];
  const guards = new Map();
  const retryWindows = new Map();
  const edits = new Map();
  const { fixture, steps } = scenario;
  // Requests to an endpoint used as experiment evidence are never converted
  // into harmless background traffic just because a step omitted its rule.
  const targetEndpoints = new Set(scenario.transition ? steps.flatMap((s) =>
    (s.respond || []).filter((reply) => !reply.background).map((reply) => reply.endpoint)) : []);
  const probe = scenario.transition && (scenario.queryProbe || scenario.draftProbe || scenario.interrupt || scenario.pathProbe)
    ? require('./transition-probes').probes(scenario, seeds) : null;
  const counts = new Map();
  const held = new Map();
  const serialized = new Map();
  const saved = new Map();
  const fieldChecks = steps.flatMap((s) => (s.checks || []).filter((c) => c.bodyFields || c.queryFields));
  // Keep submitted values out of persisted traces. Only check the requested fields.
  const verified = new WeakMap();
  let listBody;
  let record, rows, envelope, payloadKey, wrapKey;
  if (fixture) {
    const list = [...seeds].filter(([key]) => matches(fixture.list, key));
    if (list.length !== 1) throw Error('expected exactly one recorded list: ' + fixture.list);
    listBody = structuredClone(list[0][1].json);
    const read = (obj, field) => field ? field.split('.').reduce((o, k) => o?.[k], obj) : obj;
    // A path traced through a bare axios call starts at its response object: {data: body}.
    const bare = (p) => (p || '').replace(/^data\.?/, '');
    if (fixture.inferred && /^data(\.|$)/.test(fixture.items || '') && !Array.isArray(read(listBody, fixture.items)) && Array.isArray(read(listBody, bare(fixture.items)))) {
      Object.assign(fixture, { items: bare(fixture.items), total: fixture.total && bare(fixture.total) });
    }
    let payload = listBody;
    if (fixture.inferred && !Array.isArray(read(payload, fixture.items))) {
      // A composable often unwraps {code, data} or {result} before assigning list.
      const keys = Object.keys(listBody || {}).filter((k) => Array.isArray(read(listBody[k], fixture.items)));
      if (keys.length !== 1) throw Error('ambiguous or missing collection: ' + fixture.list);
      [payloadKey] = keys;
      payload = listBody[payloadKey];
      envelope = Object.fromEntries(Object.entries(listBody).filter(([k, v]) =>
        k !== payloadKey && /^(code|status|success|msg|message)$/i.test(k) && typeof v !== 'object'));
    }
    const status = (body, skip) => Object.fromEntries(Object.entries(body).filter(([k, v]) =>
      k !== skip && /^(code|status|success|msg|message)$/i.test(k) && typeof v !== 'object'));
    if (fixture.inferred && !payloadKey && fixture.items && listBody && !Array.isArray(listBody)) {
      // The recorded list is {code, data: ...}. Other replies of the same API keep that wrapper.
      wrapKey = fixture.items.split('.')[0];
      envelope = status(listBody, wrapKey);
    }
    rows = read(payload, fixture.items);
    if (!Array.isArray(rows) || !rows.length) throw Error('no fixture row at ' + fixture.items);
    // Isolate one record so that a different row cannot satisfy this object's assertion.
    const canEdit = (row) => {
      if (row == null || (!fixture.queryOnly && row[fixture.id || 'id'] == null)) return false;
      const staged = { ...row, ...fixture.initial };
      return [...(fixture.guards || []), fixture.rowWhere].filter(Boolean).every((g) => Object.hasOwn(staged, g.field) &&
        (staged[g.field] === g.value) === g.equals);
    };
    const eligible = rows.filter(canEdit);
    let selected = eligible[0];
    if (!selected) throw Error('no recorded row with id satisfies entry guards');
    if (fixture.targetField) {
      const field = fixture.targetField;
      selected = eligible.at(-1);
      const first = rows.find((row) => row?.[fixture.id || 'id'] != null &&
        String(row[fixture.id || 'id']) !== String(selected[fixture.id || 'id']) && row[field] !== selected[field]);
      if (first) rows.splice(0, rows.length, first, selected);
      else if (rows.length === 1 && Array.isArray(selected.children)) {
        const parent = selected;
        selected = parent.children.find((r) => canEdit(r) && r[field] !== parent[field] &&
          String(r[fixture.id || 'id']) !== String(parent[fixture.id || 'id']));
      } else selected = null;
      if (typeof selected?.[field] !== 'string' || !selected[field].trim()) throw Error('need two distinguishable recorded rows');
    } else rows.splice(0, rows.length, selected);
    record = Object.assign(selected, fixture.initial);
    if (!fixture.queryOnly && record[fixture.id || 'id'] == null) throw Error('missing object id');
    setTotal(rows.length);
  }
  function setTotal(n) {
    if (fixture.total) {
      const fields = fixture.total.split('.');
      const key = fields.pop();
      const target = fields.reduce((o, k) => o?.[k], payloadKey ? listBody[payloadKey] : listBody);
      if (target && (!fixture.inferred || Object.hasOwn(target, key))) target[key] = n;
    }
  }
  const wrap = (data) => (payloadKey || wrapKey ? { ...envelope, [payloadKey || wrapKey]: data } : data);
  const bind = (ep) => record ? ep.replace(/\{[^}]*\}/g, () => encodeURIComponent(record[fixture.id || 'id'])) : ep;
  const blockedCall = (ev, message) => {
    // Keep the historical message exact; key and step are structured fields
    // on the same record and remain available for concrete diagnostics.
    blocked.push({ ...ev, message });
    return { abort: true };
  };
  const backgroundPending = (ev, reason) => {
    Object.assign(ev, { via: 'background-pending', status: 'pending', background: true, reason });
    backgroundRequests.push({ key: ev.key, step: ev.step, reason });
    return { pending: true, background: true, reason };
  };
  const unexpectedTarget = (ev, reason) => {
    Object.assign(ev, { via: 'unexpected-target', status: 'pending', reason });
    return { pending: true, reason };
  };
  function answer(key, body, query, recordedFailure = false) {
    const ev = { key, step };
    requests.push(ev);
    const subset = (obj, expected) => !expected || Object.entries(expected).every(([k, v]) =>
      obj != null && Object.hasOwn(obj, k) && JSON.stringify(obj[k]) === JSON.stringify(v));
    verified.set(ev, fieldChecks.filter((check) => subset(body, check.bodyFields) && subset(query, check.queryFields)));
    const spec = steps[step];
    if (probe && spec?.query && scenario.queryProbe?.endpoint === key) {
      const reply = probe.queryReply(key, body, query, spec, ev);
      if (!reply) return blockedCall(ev, 'query input or response field not verified');
      Object.assign(ev, { via: 'mock', status: reply.status });
      return reply;
    }
    const rule = spec?.respond?.find((x) => scenario.transition ? x.endpoint === key :
      matches(bind(x.endpoint), key) || (x.verifyTarget && fixture?.targetField && matches(x.endpoint, key)));
    if (rule) {
      const n = counts.get(rule) || 0;
      counts.set(rule, n + 1);
      const reply = rule.sequence ? rule.sequence[n] : rule;
      if (!reply) return blockedCall(ev, 'sequence exhausted');
      if (scenario.transition && reply.recorded) {
        const seed = seeds.get(key);
        if (reply.background) {
          if (!seed) return backgroundPending(ev, 'background request has no recorded response');
          Object.assign(ev, { via: 'seed', status: seed.status, background: true });
          backgroundRequests.push({ key, step, reason: 'recorded normal response' });
          return { seed: true, background: true };
        }
        if (!seed || seed.json === undefined || seed.status < 200 || seed.status >= 300)
          return blockedCall(ev, `target request has no recorded successful JSON response at step ${step}`);
        Object.assign(ev, { via: 'mock', status: seed.status });
        return { body: seed.json, status: seed.status, hold: reply.hold };
      }
      if (scenario.transition && reply.background && reply.pending) {
        return backgroundPending(ev, 'unrecorded background request held without contacting the backend');
      }
      Object.assign(ev, { via: 'mock', occurrence: n + 1, status: reply.pending ? 'pending' : reply.abort ? 'abort' : reply.status || 200 });
      if (reply.background) ev.background = true;
      if (scenario.editRecovery && (step === 1 || step === 2)) {
        const [first, corrected] = [steps[1], steps[2]].map((s) => s.checks.find((c) => c.bodyFields));
        if (matches(bind(first.request), key)) {
          ev.draft = verified.get(ev).includes(first) ? 'A' : verified.get(ev).includes(corrected) ? 'B' : 'other';
          // Only the extra send after an observed correction can be judged here.
          // A missing field on the first write still blocks the scenario.
          if (step === 2 && reply.copyFields && body && typeof body === 'object' &&
              reply.copyFields.some((field) => !Object.hasOwn(body, field)) &&
              requests.some((prev) => prev.step === step && prev.draft === 'B' && prev.key === key)) {
            ev.draft = 'missing';
            ev.status = 400;
            ev.indexedKeys = Object.keys(body).length > 0 && Object.keys(body).every((k) => /^\d+$/.test(k));
            return { status: 400, body: { code: 400, msg: '提交字段缺失' } };
          }
        }
      }
      if (/^(POST|PUT|PATCH|DELETE) /.test(key) && !fixture?.queryOnly && body && typeof body === 'object') {
        // Keep payloads only in memory for equality checks within a single step.
        const prior = writes.get(key) || [];
        const payload = { query, body };
        if (prior.length) ev.sameBody = prior.some((v) => isDeepStrictEqual(v, payload));
        if (!ev.sameBody) prior.push(payload);
        writes.set(key, prior);
      }
      if (rule.verifyTarget) ev.targetMatches = matches(bind(rule.endpoint), key);
      if (reply.payload === 'search-result') {
        const field = Object.keys(reply.marker)[0];
        if (!record || typeof record[field] !== 'string') return blockedCall(ev, 'no text field for query result');
        // Snapshot before a later query mutates the same fixture, including for a held response.
        if (reply.emptyResult) {
          const old = rows.splice(0);
          setTotal(0);
          const body = structuredClone(listBody);
          rows.push(...old);
          setTotal(rows.length);
          return { ...reply, body };
        }
        const original = record[field];
        record[field] = reply.marker[field];
        const body = structuredClone(listBody);
        record[field] = original;
        return { ...reply, body };
      }
      if (ev.status >= 200 && ev.status < 300) {
        if (reply.saveAs) {
          if (body === undefined) return blockedCall(ev, 'missing JSON body for saveAs');
          saved.set(reply.saveAs, structuredClone(body));
        }
        if (reply.copyFields) {
          if (!record || !body || !reply.copyFields.every((k) => Object.hasOwn(body, k))) {
            return blockedCall(ev, 'missing submitted field for row replay');
          }
          if (reply.insertId) {
            const id = fixture.id || 'id';
            if (String(record[id]) === reply.insertId) return blockedCall(ev, 'new ID conflicts with seed');
            // The isolated list shows only the newly created object after the write.
            record = { [id]: reply.insertId };
            if (scenario.writeProbe === 'create-ok' || scenario.writeRetry === 'create-retry') {
              for (const k of reply.optionalFields || []) {
                if (k !== id && !['__proto__', 'prototype', 'constructor'].includes(k) && Object.hasOwn(body, k) &&
                    typeof body[k] === 'string') record[k] = body[k];
              }
            }
            rows.splice(0, rows.length, record);
            setTotal(1);
          }
          for (const k of reply.copyFields) {
            if (refresh && !reply.insertId && typeof record[k] === 'string' && typeof body[k] === 'string' &&
                record[k].trim() && body[k].trim() && body[k] !== record[k]) {
              refresh.push([record[k].trim(), body[k].trim()]);
            }
            record[k] = body[k];
          }
        }
      }
      if (record && reply.effects && ev.status >= 200 && ev.status < 300) Object.assign(record, reply.effects);
      if (record && reply.remove && ev.status >= 200 && ev.status < 300) {
        rows.splice(0);
        setTotal(0);
      }
      if (fixture?.inferred && reply.payload) {
        if (reply.payload === 'record-option') {
          const value = record?.[reply.field];
          const items = ['number', 'string', 'boolean'].includes(typeof value) ? [{ value, label: String(value) }] : [];
          ev.via = 'inferred-record-option';
          return { ...reply, body: wrap(items) };
        }
        if (reply.payload === 'saved' && !saved.has(reply.readFrom)) return blockedCall(ev, 'no successful prior write');
        const data = reply.payload === 'row' ? { ...record } : reply.payload === 'empty-list' ? [] :
          reply.payload === 'saved' ? saved.get(reply.readFrom) : null;
        return { ...reply, body: wrap(data) };
      }
      if (reply.recordKey && record) {
        return { ...reply, body: { ...reply.body, [reply.recordKey]: { ...record } } };
      }
      return reply;
    }
    if (scenario.transition && step >= 0 && targetEndpoints.has(key)) {
      return unexpectedTarget(ev, `target request occurred outside its planned step: ${key}`);
    }
    if (fixture && matches(fixture.list, key)) {
      ev.via = 'fixture';
      ev.status = 200;
      return { body: listBody };
    }
    if (seeds.has(key)) {
      ev.via = 'seed';
      ev.status = seeds.get(key).status;
      if (scenario.transition) {
        ev.background = true;
        backgroundRequests.push({ key, step, reason: 'recorded normal response' });
      }
      return { seed: true };
    }
    if (fixture?.inferred && fixture.idLists?.some((ep) => matches(bind(ep), key))) {
      ev.via = 'inferred-empty-ids';
      ev.status = 200;
      return { body: wrap([]) };
    }
    if (recordedFailure && key.startsWith('GET ')) {
      Object.assign(ev, { via: 'recorded-failure', status: 'abort' });
      return { abort: true };
    }
    // A click can send requests that the single-target follow-up recording did
    // not enumerate. Holding an unknown request is isolated replay, not a
    // fabricated success, and does not invalidate an otherwise complete pair.
    // The target request still has to be observed at its own step.
    if (scenario.transition) {
      return backgroundPending(ev, 'unobserved background request held pending');
    }
    return blockedCall(ev, 'unmatched request');
  }

  async function checkpoint(page, index, dir, shot, state, storeImage, timing) {
    timing?.phase('assertions');
    const retryBlocked = failureWindow?.retryBlocked && index === 2;
    const s = retryBlocked ? { ...steps[index], checks: [] } : steps[index];
    const checks = retryBlocked ? [{ check: { retryAvailable: true }, actual: failureWindow.retryBlocked,
      expected: 'clickable', ok: false }] : [];
    if (scenario.editRecovery && index === 2) {
      const malformed = requests.filter((r) => r.step === index && r.draft === 'missing').length;
      checks.push({ check: { missingEditField: s.checks[0].request }, actual: malformed, expected: 0, ok: !malformed });
    }
    // All visibility checks refer to the same frame. Share one transition window,
    // even if both the expected value and the old value are wrong.
    const visibility = new Map();
    await Promise.all(s.checks.filter((c) => typeof c.visible === 'boolean' && c.selector).map(async (c) => {
      const loc = page.locator(c.selector).first();
      let visible = await loc.isVisible();
      for (let i = 0; visible !== c.visible && i < 6; i++) {
        await page.waitForTimeout(250);
        visible = await loc.isVisible();
      }
      visibility.set(c, visible);
    }));
    for (const check of s.checks) {
      let actual, expected;
      if (check.request) {
        if (check.count === 1 && requests.some((e) => e.step === index && e.targetMatches === false)) {
          checks.push({ check: { target: check.request }, expected: true, actual: false, ok: false });
        }
        const sent = requests.filter((e) => e.step === index && matches(bind(check.request), e.key)
          && (!check.status || check.status === e.status));
        const matchesFields = (e) => !(check.bodyFields || check.queryFields) || verified.get(e).includes(check);
        if (failureWindow && s.checks.some((c) => c.staleWithoutFeedback) && check.status === 500) {
          // The first request proves setup. Subsequent sends, before any new user
          // action, are separate observations. Store only the match bits, not bodies.
          const matched = sent.map(matchesFields);
          failureWindow.matched = matched;
          checks.push({ check, actual: matched[0] ? 1 : 0, expected: 1,
            ok: matched[0] === true && matched.length === failureWindow.attempts && failureWindow.quiet });
          if (matched.length > 1 && matched[0]) {
            checks.push({ check: { repeatedSearchFields: check.request }, actual: matched.slice(1),
              expected: 'same query as the first request', ok: matched.every(Boolean) });
          }
          continue;
        }
        actual = sent.filter(matchesFields).length;
        expected = check.count ?? 1;
      } else if (check.staleWithoutFeedback) {
        const retained = await page.locator(check.staleWithoutFeedback).first().isVisible();
        const fresh = (await page.evaluate(feedbackInPage)).filter((line) => !previousFeedback.includes(line));
        const notices = await page.evaluate((i) => (window.__functionMessages || []).some((m) => m.step === i), index);
        actual = { retained, feedback: notices || fresh.length > 0 };
        checks.push({ check, actual, expected: 'clear stale rows or show feedback', ok: !retained || actual.feedback });
        if (!initiallyBusy && failureWindow) {
          checks.push({ check: { loadingAfterFailure: true }, actual: failureWindow.busy, expected: false,
            ok: !failureWindow.busy });
        }
        continue;
      } else if (check.message) {
        actual = await page.evaluate(({ i, msg }) => window.__functionMessages?.some((e) => e.step === i && e.text.includes(msg)) || false,
          { i: index, msg: check.message });
        expected = check.present ?? true;
      } else {
        const loc = page.locator(check.selector).first();
        if (check.inputRecordField) {
          expected = record?.[check.inputRecordField];
          if (typeof expected !== 'string' || !expected || expected === 'UX-edit-731' ||
              (scenario.editRecovery && expected === 'UX-edit-732')) throw Error('missing distinct text in source row');
          actual = await loc.inputValue({ timeout: 1500 });
        } else if (check.recordField) {
          if (!record || !Object.hasOwn(record, check.recordField)) throw Error('unknown record field: ' + check.recordField);
          const value = record[check.recordField];
          expected = String(check.labels?.[value] ?? value);
          actual = (await loc.innerText({ timeout: 1500 })).trim();
        } else if (check.notValue !== undefined) {
          actual = await loc.inputValue({ timeout: 1500 });
          checks.push({ check, expected: { notValue: check.notValue }, actual, ok: actual !== check.notValue });
          continue;
        } else if (check.value !== undefined) {
          actual = await loc.inputValue({ timeout: 1500 });
          expected = check.value;
        } else {
          actual = visibility.get(check);
          expected = check.visible;
        }
      }
      checks.push({ check, expected, actual, ok: actual === expected });
    }
    timing?.phase('stepImage');
    let image = shot + '-step-' + (index + 1) + '.png';
    const png = await page.screenshot({ path: storeImage ? undefined : path.join(dir, image), fullPage: true, animations: 'disabled', caret: 'hide' });
    const stored = storeImage?.(image, png);
    if (stored) image = stored.image;
    timing?.phase('uxSnapshot');
    const { messages, ux } = await page.evaluate(({ i, input }) => ({
      messages: (window.__functionMessages || []).filter((x) => x.step === i),
      ux: window.__functionUX?.finish(input),
    }), { i: index, input: { cancel: s.outcome === 'cancel', open: s.outcome === 'open', refresh } });
    if (ux) {
      const events = requests.filter((e) => e.step === index && e.via === 'mock');
      const settled = events.length && events.every((e) => e.finishedAtStep === index && completed.has(e));
      ux.settled = !!settled;
      ux.quietMs = settled ? Math.max(0, clock() - Math.max(...events.map((e) => completed.get(e)))) : 0;
      if (confirmation) ux.beforeWait = confirmation;
    }
    const edit = edits.get(index);
    if (edit?.outcome === 'clicked' && !requests.some((r) => r.step === index && /^(PUT|POST|PATCH) /.test(r.key) && r.via === 'mock')) {
      edit.validationBlocked = !!await page.locator('[role="dialog"]:visible :is(.el-form-item.is-error, .ant-form-item-has-error, [aria-invalid="true"], :invalid):visible').count();
    }
    const guard = guards.get(index);
    if (probe) {
      Object.assign(state, await probe.snapshot(page));
      if (scenario.queryProbe) state.busy = await page.evaluate(resultBusyInPage);
    }
    if (retryWindows.has(index)) state.retryWindow = retryWindows.get(index);
    checkpoints.push({ ...state, ...(guard && {guard}), ...(ux && { ux }), ...(edit && { edit }), function: s.function, outcome: s.outcome, objectId: record?.[fixture.id || 'id'], image, ...(stored && {imageSha256:stored.digest}), messages, checks });
    return png;
  }
  return {
    answer, checkpoint, prepareProbe: probe?.prepare,
    observe(page, now) {
      clock = now;
      page.on('requestfinished', finished);
      page.on('requestfailed', (req) => {
        const ev = tracked.get(req);
        if (scenario.transition && ev) ev.cancelled = true;
        if (ev?.status === 'abort') finished(req);
      });
    },
    track(req) {
      const event = requests.at(-1);
      tracked.set(req, event);
      if (!scenario.transition || event.via !== 'mock') return;
      const prior = previous.get(event.key);
      if (prior && prior.event.step === event.step && event.status === 500 &&
          prior.event.status === 500 && prior.event.finishedAtStep === event.step &&
          retryUrl(prior.req) === retryUrl(req) &&
          isDeepStrictEqual(prior.req.postDataBuffer(), req.postDataBuffer()))
        event.serialRetry = true;
      if (prior && prior.event.step === event.step - 1 && prior.event.status === 'pending' &&
          prior.event.finishedAtStep == null && prior.req.url() === req.url() &&
          isDeepStrictEqual(prior.req.postDataBuffer(), req.postDataBuffer()))
        event.repeatedPending = true;
      previous.set(event.key, { event, req });
    },
    async confirmUX(page, i, wait) {
      if (scenario.editRecovery && i === 2 && requests.some((r) => r.step === i && r.draft === 'missing')) {
        await wait(3500);
      }
      // Do not delay a planned retry or disturb the ordering of held responses.
      if ((i !== steps.length - 1 && !(scenario.writeRetry && i === 1)) || failureWindow || held.size) return;
      const events = requests.filter((e) => e.step === i && e.via === 'mock');
      if (!events.length || !events.every((e) => e.finishedAtStep === i)) return;
      const failed = events.some((e) => e.status === 'abort' || e.status >= 400);
      const first = await page.evaluate((index) => {
        const ui = window.__functionUX?.sample();
        if (ui) ui.notified = window.__functionMessages.some((m) => m.step === index);
        return ui;
      }, i);
      if (first && (first.loading || (failed && (first.disabled || !(first.inline || first.notified))))) {
        confirmation = first;
        await wait(2000);
      }
    },
    async rowEntry(page, action) {
      const text = record[fixture.targetField];
      const row = page.locator('tr:visible, [role="row"]:visible, li:visible, .aside-list__item:visible')
        .filter({ has: page.getByText(text, { exact: true }) }).filter({ has: page.locator(action.click) });
      if (await row.count() !== 1) throw Error('cannot uniquely identify the intended row');
      let button = row.locator(action.click + ' >> visible=true');
      if (!await button.count() && action.or) button = row.locator(action.or + ' >> visible=true');
      await button.click({ timeout: 2500 });
    },
    async editSubmit(page, options, settle) {
      edits.set(step, await submitEdit(page, options, settle));
    },
    hold(name, deliver) {
      const event = requests.at(-1);
      const group = held.get(name) || [];
      group.push({ event, deliver, status: event.status });
      held.set(name, group);
      Object.assign(event, { hold: name, status: 'held' });
    },
    async resumeSearch(page, settle) {
      if (!held.has('first-search') || step !== 1 || !fixture?.queryOnly) return false;
      const sent = () => requests.some((e) => e.step === step && matches(fixture.list, e.key));
      if (sent()) return false;
      // An enabled form may queue or ignore a second search while a request is pending.
      await this.release('first-search');
      await settle();
      await settle();
      const retry = !sent();
      serialized.set('first-search', retry ? 'retry-after-completion' : 'queued');
      return retry;
    },
    noteSubmitGuard(guard) {
      edits.set(step, { outcome: 'guarded', guard });
    },
    async settleTransitionFailure(index, advanceBy) {
      const key = steps[index].fail ? scenario.queryProbe.endpoint : steps[index].respond.find(r => r.status === 500)?.endpoint;
      if (!key) return;
      const attempts = () => requests.filter(r => r.step === index && r.key === key);
      if (!attempts().length) return;
      // Keep automatic retries in the original action. The following user
      // action starts only after the last failed response has been quiet.
      for (let elapsed = 0; elapsed <= 6400; elapsed += 400) {
        const sent = attempts();
        const last = sent.at(-1);
        const quietMs = completed.has(last) ? clock() - completed.get(last) : 0;
        if ((quietMs >= 1600 && (!steps[index].fail || elapsed >= 4800)) || elapsed === 6400) {
          retryWindows.set(index, { attempts: sent.length, quietMs });
          return;
        }
        await advanceBy(400);
      }
    },
    async guardedTransition(page, action, settle) {
      const before = await targetState(page, action, true);
      const kind = before?.kind || null;
      if (!kind || !OPERATION_GUARD_KINDS.has(kind)) return false;
      const start = clock();
      await settle();
      const confirmedMs = clock() - start;
      const after = await targetState(page, action, true);
      if (!after || after.kind !== kind || confirmedMs < 600) return false;
      const detail = after.detail || before.detail;
      guards.set(step, guardRecord(kind, confirmedMs, action, detail));
      return true;
    },
    async classifyActionFailure(page, action, error, expectedUrl) {
      let kind = 'action-failed';
      let detail = String(error || '').split('\n')[0].slice(0, 160);
      if (expectedUrl && page.url()) {
        kind = 'page-navigated';
        detail = `action left the expected page: ${expectedUrl} -> ${page.url()}`;
      } else {
        const state = await targetState(page, action, true).catch(() => null);
        if (state?.kind) { kind = state.kind; detail = state.detail || detail; }
        else if (/Timeout/i.test(String(error))) kind = 'click-timeout';
      }
      const record = guardRecord(kind, 0, action, detail, {
        step,
        action: JSON.stringify(action).slice(0, 160),
      });
      actionFailures.push(record);
      return record;
    },
    async waitForFailure(page, advanceBy) {
      // Poll in page time. Require a quiet interval after the last automatic
      // retry before a user retry can start. Bound long or endless retry loops.
      const attempts = () => requests.filter((r) => r.step === step && r.status === 500 &&
        matches(fixture.list, r.key)).length;
      let count = attempts(), quiet = 0, busy = false;
      for (let elapsed = 500; elapsed <= 12000; elapsed += 500) {
        await advanceBy(500);
        const current = attempts();
        quiet = current === count ? quiet + 500 : 0;
        count = current;
        if (elapsed < 4500) continue;
        const active = await page.evaluate(resultBusyInPage);
        if ((elapsed >= 5500 && quiet >= 2000) || elapsed === 12000) {
          failureWindow = { attempts: count, elapsed, quiet: quiet >= 2000, busy: active && busy };
          return;
        }
        busy = active;
      }
    },
    async retryBlocked(page, action, settle) {
      if (!failureWindow || !failureWindow.quiet || step !== 2 || !fixture?.queryOnly) return false;
      const state = await targetState(page, action);
      const guard = state?.kind === 'disabled' ? 'disabled' : null;
      if (!guard) return false;
      await settle();
      if ((await targetState(page, action))?.kind !== guard) return false;
      failureWindow.retryBlocked = guard;
      return true;
    },
    async pendingSubmitGuard(page, action) {
      if (!action.optional || !action.click || steps[step]?.outcome !== 'pending' ||
          (!scenario.repeatTransition && edits.get(step - 1)?.outcome !== 'clicked') ||
          !requests.some((r) => r.step === step - 1 && (r.status === 'pending' ||
            (scenario.pathProbe && r.status === 'held')))) return;
      return clickGuard(page, action);
    },
    async beforeSearch(page, action, settle) {
      if (!held.has('first-search') || step !== 1 || !fixture?.queryOnly) return;
      const guard = await clickGuard(page, action);
      if (!guard) return;
      // The user cannot issue B yet. Verify that they can do so once A finishes.
      await this.release('first-search');
      serialized.set('first-search', guard);
      await settle();
    },
    async release(name) {
      if (serialized.has(name)) return;
      const items = held.get(name);
      if (!items) throw Error('read was not intercepted: ' + name);
      for (const item of items) {
        await item.deliver();
        Object.assign(item.event, { status: item.status, deliveredAtStep: step });
      }
      held.delete(name);
    },
    async begin(page, i) {
      step = i;
      if (steps[i].checks?.some((c) => c.staleWithoutFeedback)) {
        previousFeedback = await page.evaluate(feedbackInPage);
        initiallyBusy = await page.evaluate(resultBusyInPage);
      }
      writes.clear();
      confirmation = null;
      const replies = steps[i].respond || [];
      refresh = replies.some((r) => (r.sequence || [r]).some((v) => v.copyFields)) ? [] : null;
      const failure = replies.some((r) => (r.sequence || [r]).some((v) => v.abort || v.status >= 400));
      await page.evaluate(({ index, options }) => {
        window.__functionStep = index;
        window.__functionUX?.begin(options);
      }, { index: i, options: { failure, refresh: !!refresh, write: failure || steps[i].outcome === 'cancel' } });
    },
    trace() {
      const unused = steps.flatMap((s, i) => s.respond.filter((r) => r.required && !counts.has(r) && !(i === 2 && failureWindow?.retryBlocked)).map((r) => ({
        step: i, endpoint: r.endpoint, reason: `target request not observed at step ${i + 1}`,
      })));
      // Preserve the public trace shape. The held event already carries its
      // endpoint and step in `requests`, so `unused` only names the pending
      // release group as it did before multi-request support.
      for (const name of held.keys()) unused.push({ hold: name });
      return {
        requests, blocked, unused, checkpoints,
        ...(backgroundRequests.length && { backgroundRequests }),
        ...(actionFailures.length && { actionFailures }),
        ...(failureWindow && { failureWindow }),
        ...(serialized.size && { searchGuard: serialized.get('first-search') }),
        objectId: record?.[fixture.id || 'id'],
      };
    },
  };
}

module.exports = { replay, matches, targetState, guardRecord };
