'use strict';

require('./project-temp');

// Fill in what the source could not tell about a create or edit form from the page state the
// breadth run saved after clicking its entry. A form that a child component, a helper call or a
// config object renders looks the same in the DOM. Nothing is observed without such a state.
const fs = require('fs');
const path = require('path');

const slugOf = (route) => route.replace(/[^\w]+/g, '_').replace(/^_|_$/g, '') || 'root';

// Runs in the page. The dialog is found by its ARIA role, not by a UI library class.
function readDialog() {
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  const dialogs = [...document.querySelectorAll('[role=dialog]')].filter(shown);
  // the innermost one: a wrapper with the same role may surround it
  const dialog = dialogs.filter((d) => !dialogs.some((o) => o !== d && d.contains(o))).pop();
  if (!dialog) return null;
  const text = (el) => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const inputs = [...dialog.querySelectorAll('input')].filter((i) => shown(i) && ['text', ''].includes(i.getAttribute('type') || '') && !i.readOnly && !i.disabled)
    .map((i) => {
      let holder = i.parentElement;
      while (holder && holder !== dialog && !holder.querySelector('label')) holder = holder.parentElement;
      const label = holder && holder !== dialog ? text(holder.querySelector('label')) : '';
      return { label, placeholder: i.getAttribute('placeholder') || '' };
    });
  const buttons = [...dialog.querySelectorAll('button')].filter(shown).map((b) => ({ text: text(b), aria: b.getAttribute('aria-label') || '' }));
  return { inputs, buttons };
}

const quote = (s) => !/["']/.test(s) && s;
function form(found) {
  const count = (k, v) => found.inputs.filter((i) => i[k] === v).length;
  const inputs = [];
  for (const i of found.inputs) {
    // a label names one field; a placeholder like "请输入" is shared by many
    if (quote(i.label) && count('label', i.label) === 1) inputs.push({ field: i.label, by: 'observed-label',
      selector: 'xpath=(//*[@role="dialog"]//label[normalize-space()="' + i.label + '"]/ancestor::*[.//input][1]//input)[1]' });
    else if (quote(i.placeholder) && count('placeholder', i.placeholder) === 1) inputs.push({ field: i.placeholder, by: 'observed-placeholder',
      selector: 'xpath=//*[@role="dialog"]//input[@placeholder="' + i.placeholder + '"]' });
  }
  const pick = (re, aria) => {
    const b = found.buttons.find((x) => re.test(x.text.replace(/\s/g, ''))) || (aria && found.buttons.find((x) => !x.text && aria.test(x.aria)));
    if (!b || !quote(b.text || b.aria)) return null;
    return { label: b.text || b.aria, action: { click: 'xpath=//*[@role="dialog"]//button[' +
      (b.text ? 'normalize-space()="' + b.text + '"' : '@aria-label="' + b.aria + '"') + ']' } };
  };
  return { inputs, cancel: pick(/^(取消|关闭|cancel|close)$/i, /close|关闭/i), submit: pick(/^(确定|确认|提交|保存|save|submit|ok|confirm)$/i) };
}

// The state after one click on this entry: `click:click "新增" src/views/user.vue:8` → new:c01
function stateOf(runDir, route, evidence) {
  const dir = path.join(runDir, '5-render', 'clicks', slugOf(route));
  const file = path.join(dir, 'report.json');
  if (!fs.existsSync(file)) return null;
  for (const c of JSON.parse(fs.readFileSync(file, 'utf8')).candidates) {
    const id = /^(?:new|merged):(c\d+)$/.exec(c.outcome || '')?.[1];
    if (!id || c.kind !== 'click' || c.id.includes('" > "') || (c.actionErrors || []).length) continue;
    if (evidence.some((e) => c.id.endsWith(' ' + e.file + ':' + e.line)) && fs.existsSync(path.join(dir, id + '.html'))) return path.join(dir, id + '.html');
  }
  return null;
}

// The list of a page whose data never reaches a page variable (a table component loads it itself):
// the one recorded response with an array of records whose first row is on the normal page.
function collectionOf(runDir, route) {
  const dir = path.join(runDir, '5-render', 'endpoints', slugOf(route));
  if (!fs.existsSync(path.join(dir, 'seeds.json')) || !fs.existsSync(path.join(dir, 'baseline.html'))) return null;
  const seeds = JSON.parse(fs.readFileSync(path.join(dir, 'seeds.json'), 'utf8'));
  // the saved normal page; report.json keeps only the first characters of its text
  const text = fs.readFileSync(path.join(dir, 'baseline.html'), 'utf8');
  const found = [];
  const walk = (value, at, parent, depth) => {
    if (Array.isArray(value)) {
      const row = value[0];
      if (row && typeof row === 'object' && !Array.isArray(row) && row.id != null) {
        const shown = Object.values(row).filter((v) => ['string', 'number'].includes(typeof v) && String(v).length > 1 && text.includes(String(v))).length;
        found.push({ items: at.join('.'), shown, total: parent && typeof parent.total === 'number' ? at.slice(0, -1).concat('total').join('.') : undefined });
      }
    } else if (value && typeof value === 'object' && depth < 3) for (const [k, v] of Object.entries(value)) walk(v, at.concat(k), value, depth + 1);
  };
  const all = [];
  for (const [key, seed] of Object.entries(seeds)) {
    if (!/^(GET|POST) /.test(key)) continue;
    found.length = 0;
    walk(seed.body, [], null, 0);
    all.push(...found.map((x) => ({ endpoint: key, ...x })));
  }
  const best = Math.max(0, ...all.map((x) => x.shown));
  const top = all.filter((x) => x.shown === best);
  if (best < 2 || top.length !== 1) return null;
  const { shown, ...collection } = top[0];
  return { ...collection, via: 'observed', evidence: shown + ' values of the first record are on the normal page' };
}

async function observe(runDir, functions, bindings) {
  const todo = functions.filter((f) => ['create', 'update'].includes(f.op) && (!bindings[f.id].inputs.length || !bindings[f.id].cancel))
    .map((f) => [f, stateOf(runDir, f.route, f.evidence)]).filter(([, state]) => state);
  if (!todo.length) return;
  const { chromium } = require('playwright-core');
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, javaScriptEnabled: false });
    for (const [f, state] of todo) {
      await page.goto('file://' + state);
      const found = await page.evaluate(readDialog);
      const b = bindings[f.id];
      b.observed = { state: path.relative(runDir, state), dialog: !!found };
      if (!found) continue;
      const seen = form(found);
      b.observed.form = seen.inputs.map((i) => i.selector).sort().join('|');
      if (!b.inputs.length) b.inputs = seen.inputs;
      for (const key of ['cancel', 'submit']) {
        if (b[key] || !seen[key]) continue;
        b.buttons['observed-' + key] = seen[key];
        b[key] = 'observed-' + key;
      }
    }
  } finally { await browser.close(); }
}

module.exports = { observe, form, stateOf, collectionOf };
