#!/usr/bin/env node
'use strict';

require('./project-temp');

// Click probe: which response fields reach the screen only after a click.
// Every string field (and large number) of the first row of each recorded response is replaced by a
// unique marker. The page is opened once per click of the click list; the markers visible before the
// click are compared with those visible after it. A marker that appears only after the click proves
// "this field of this endpoint is shown by this click" on the rendered page, without reading code.
// Used to confirm or leave open the links that flow-links.js could not check on the initial page
// (links through an event handler, links by name only).
//   - Small numbers, booleans and dates are not marked: replacing them changes what the page does.
//   - Requests that are not recorded and are not GET are answered with an empty 200 and listed: the
//     probe must never write to a real backend.
//
// Usage: node click-probe.js --config <project.json> --root <repo> --graph <graph.json> --run <dir with <page>/seeds.json>
//                            [--flow flow.json] [--max 0] [--jobs 8] --out probe.json
// Pages are probed side by side (--jobs page opens at a time); the clicks of one page stay one after another,
// because clicking stops as soon as every marked field of the page has been seen.

const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');
const { queue, network, observe, settlePage, probeEntry } = require('./render-control');
const { pointsOfFile } = require('./points');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }
const OVERLAY = '[role=dialog],[role=alertdialog],.el-dialog,.el-drawer,.el-popover,.el-popper,.el-message-box,.el-overlay,.ant-modal,.ant-drawer,.ant-popover';

// runs in the page: every marker the user can see, and whether it sits in an overlay
function scanInPage(overlaySel) {
  const re = /QZX\d+K|88\d{4}(?!\d)/g;
  const out = [];
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && (el.checkVisibility ? el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) : true); };
  const unitsOf = (el) => { const u = []; for (let e = el; e; e = e.parentElement) if (e.dataset && e.dataset.u) u.push(...e.dataset.u.split(' ')); return u; };
  // source files of the components that render this element (development builds of Vue 2 and Vue 3 keep them)
  const filesOf = (el) => {
    const f = new Set();
    for (let e = el; e; e = e.parentElement) {
      for (let c = e.__vueParentComponent; c; c = c.parent) if (c.type && c.type.__file) f.add(c.type.__file);
      for (let v = e.__vue__; v; v = v.$parent) if (v.$options && v.$options.__file) f.add(v.$options.__file);
      if (e.__vueParentComponent || e.__vue__) break;
    }
    return [...f];
  };
  const put = (el, s, kind) => { for (const m of String(s || '').match(re) || []) out.push({ marker: m, kind, overlay: !!el.closest(overlaySel), units: unitsOf(el), files: filesOf(el) }); };
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) { if (re.test(n.nodeValue)) { re.lastIndex = 0; if (n.parentElement && shown(n.parentElement)) put(n.parentElement, n.nodeValue, 'text'); } re.lastIndex = 0; }
  for (const el of document.querySelectorAll('input,textarea,select')) if (shown(el)) put(el, el.value, 'input');
  for (const el of document.querySelectorAll('[title],[placeholder],[alt],img[src]')) if (shown(el)) put(el, `${el.getAttribute('title') || ''} ${el.getAttribute('placeholder') || ''} ${el.getAttribute('alt') || ''} ${el.tagName === 'IMG' ? el.getAttribute('src') : ''}`, 'attr');
  const units = new Set();
  for (const el of document.querySelectorAll('[data-u]')) if (shown(el)) el.dataset.u.split(' ').forEach((u) => units.add(u));
  return { found: out, overlays: [...document.querySelectorAll(overlaySel)].filter(shown).length, units: [...units], text: document.body.innerText.replace(/\s+/g, ' ').slice(0, 20000) };
}

// fields that usually identify or steer things (ids, codes, types, paths): marking them can break the page
const ID_LIKE = /^(id|pid|key|code|value|type|perm|perms|component|icon|path|redirect|routeName|routePath)$|Id$|_id$/i;

function mark(body, key, table, trusted, skipKeys) {
  const copy = JSON.parse(JSON.stringify(body));
  const walk = (v, p, depth, set) => {
    if (depth > 8) return;
    if (Array.isArray(v)) { if (v.length && v[0] && typeof v[0] === 'object') walk(v[0], `${p}[]`, depth + 1); return; }
    if (!v || typeof v !== 'object') return;
    for (const k of Object.keys(v)) {
      const q = p ? `${p}.${k}` : k; const x = v[k];
      // top-level scalars (result code, message) steer the request wrapper: leave them alone
      if (depth === 0 && (typeof x !== 'object' || x === null)) continue;
      // a link that the static analysis traced with certainty is trusted: its field is not marked and not looked for
      if (trusted && trusted.has(`${key} ${q}`) && (typeof x !== 'object' || x === null)) continue;
      if (skipKeys && skipKeys.test(k) && (typeof x !== 'object' || x === null)) continue;
      if (typeof x === 'string' && x.length && !/^\d{4}-\d\d-\d\d|^https?:|^data:|^#|^\//.test(x)) { const m = `QZX${table.size + 100}K`; table.set(m, `${key} ${q}`); v[k] = m; } else if (typeof x === 'number' && Number.isInteger(x) && x > 1000 && x < 1e9 && p.includes('[]')) { const m = 880000 + table.size; table.set(String(m), `${key} ${q}`); v[k] = m; } else walk(x, q, depth + 1);
    }
  };
  walk(copy, '', 0);
  return copy;
}

// An empty reference cannot establish absence. A redirected login page can
// also contain common layout blocks, so check the recorded destination.
function validReference(ref, recorded) {
  if (!ref.ok || !ref.unitsBefore?.length) return false;
  if (recorded.finalUrl && ref.finalUrl !== recorded.finalUrl) return false;
  return !recorded.baselineUnits?.length || recorded.baselineUnits.some(u => ref.unitsBefore.includes(u));
}

async function main() {
  const cfg = JSON.parse(fs.readFileSync(arg('config'), 'utf8'));
  const root = path.resolve(arg('root'));
  const graph = JSON.parse(fs.readFileSync(arg('graph'), 'utf8'));
  const run = path.resolve(arg('run'));
  const cap = Number(arg('max') ?? 0);
  if (!Number.isSafeInteger(cap) || cap < 0) throw new Error('--max must be a nonnegative integer');
  const max = cap === 0 ? Infinity : cap;
  const isApi = (req) => ['xhr', 'fetch'].includes(req.resourceType()) && !/\.(js|ts|vue|css|map|svg|png|json5?|woff2?|ttf|eot|otf|ico|gif|jpe?g|webp)(\?|$)/.test(new URL(req.url()).pathname.replace(/\.json$/, cfg.jsonIsApi ? '' : '.json')) && !/sockjs|__vite|hot-update/.test(req.url());
  const keyOf = (req) => `${req.method()} ${new URL(req.url()).pathname}`;
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome', headless: true });
  let storageState;
  const newContext = async (replay = false) => {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, storageState, ...(replay ? { serviceWorkers:'block' } : {}) });
    // the error / warning layer a dev server draws over the page is not part of the product and must not catch clicks
    await ctx.addInitScript(() => {
      const hide = () => { if (!document.documentElement || document.getElementById('__ux_no_dev_overlay')) return; const st = document.createElement('style'); st.id = '__ux_no_dev_overlay'; st.textContent = '#webpack-dev-server-client-overlay, #rspack-dev-server-client-overlay, vite-error-overlay, vite-plugin-checker-error-overlay { display: none !important; pointer-events: none !important; }'; document.documentElement.appendChild(st); };
      hide(); document.addEventListener('DOMContentLoaded', hide);
    });
    const stubs = cfg.stubs || {};
    await ctx.route('**/*', async (r) => {
      const req = r.request(), k = keyOf(req);
      if (isApi(req) && stubs[k] !== undefined)
        return r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(stubs[k]) });
      if (replay && !['GET', 'HEAD', 'OPTIONS'].includes(req.method())) return r.abort('blockedbyclient');
      return r.fallback();
    });
    return ctx;
  };
  const { sessionPath, readSession } = require('./session-cache');
  const routes = Object.keys(graph.pages);
  const cache = process.argv.includes('--fast') && !process.argv.includes('--verify-all') &&
    routes.length === 1 && arg('inventory') && arg('cache-dir');
  storageState = readSession(sessionPath(cache, cfg, true));
  let fromRecord = !!storageState;
  const login = async () => {
    fromRecord = false;
    storageState = undefined;
    const context = await newContext(); const p = await context.newPage();
    await p.goto(cfg.login.url, { waitUntil: 'networkidle' }).catch(() => {});
    for (const step of cfg.login.steps || []) {
      if (step.fill) await p.fill(step.fill[0], step.fill[1]);
      if (step.click) await p.click(step.click);
      if (step.storage) await p.evaluate((kv) => { for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, typeof v === 'string' ? v : JSON.stringify(v)); }, step.storage);
      if (step.cookie) await context.addCookies(step.cookie.map((c) => ({ url: cfg.login.url, ...c })));
    }
    await p.waitForTimeout(cfg.login.wait || 2500);
    storageState = await context.storageState(); await context.close();
  };
  if (cfg.login && !fromRecord) await login();
  const seedDirs = {};
  for (const d of fs.readdirSync(run)) { const rf = path.join(run, d, 'report.json'); const sf = path.join(run, d, 'seeds.json'); if (fs.existsSync(rf) && fs.existsSync(sf)) seedDirs[JSON.parse(fs.readFileSync(rf, 'utf8')).route] = sf; }

  // Default: fields whose link was traced through the code and found in the recording are trusted and skipped;
  // only the remaining fields are marked, and clicking stops as soon as every marked field has been seen.
  // --verify-all marks every field and tries every click (slower; gives the numbers for checking the static analysis).
  const verifyAll = process.argv.includes('--verify-all');
  const fast = process.argv.includes('--fast') && !verifyAll;
  const adaptive = fast && cfg.adaptiveWait !== false;
  const targets = ':is(button, a, [role=button], li, .link-type, span, i):visible';
  const flowIn = arg('flow') ? JSON.parse(fs.readFileSync(arg('flow'), 'utf8')) : null;
  const trustedOf = (route) => {
    const t = new Set();
    if (flowIn) for (const c of Object.values(flowIn.components)) if ((c.pages || []).includes(route)) for (const d of c.decisions || []) for (const x of (d.flow || {})[route] || []) if (x.verified && !x.afterEvent) t.add(`${x.endpoint} ${x.path}`);
    return verifyAll ? null : t;
  };
  const out = {};
  const seenOn = {};
  for (const sf of Object.values(seedDirs)) for (const key of Object.keys(JSON.parse(fs.readFileSync(sf, 'utf8')))) seenOn[key] = (seenOn[key] || 0) + 1;
  const slots = queue(Math.max(1, Number(arg('jobs')) || 8));
  const probePage = async ([route, pg]) => {
    if (!seedDirs[route]) return;
    const seeds = JSON.parse(fs.readFileSync(seedDirs[route], 'utf8'));
    let table = new Map(); let bodies = {}; let markedKeys = new Set();
    const trusted = trustedOf(route);
    // an endpoint that every page requests (menu, routes, current user) belongs to the page shell: marking it can break navigation
    const shared = (key) => Object.keys(seedDirs).length >= 2 && seenOn[key] === Object.keys(seedDirs).length;
    const build = (how, skipKeys) => { table = new Map(); bodies = {}; markedKeys = new Set(); for (const [key, s] of Object.entries(seeds)) { const n0 = table.size; bodies[key] = how !== 'plain' && s && s.body && typeof s.body === 'object' && !(pg.endpoints[key] || {}).shell && !shared(key) ? mark(s.body, key, table, trusted, skipKeys) : s.body; if (table.size > n0) markedKeys.add(key); } };
    // the click list: every @click of the page's templates that has a visible label
    const clicks = []; const seen = new Set();
    for (const f of pg.components.filter((x) => x.endsWith('.vue'))) {
      let src; try { src = fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, ''); } catch (e) { continue; }
      for (const p of pointsOfFile(f, src)) {
        if (p.kind !== 'event' || p.attr !== 'click' || !p.label) continue;
        const k = `${p.label}|${p.handler || p.expr}`; if (seen.has(k)) continue; seen.add(k);
        clicks.push({ label: p.label, file: f, line: p.line, handler: p.handler || null, inRow: !!p.inLoop });
      }
    }
    const invUnits = arg('inventory') ? JSON.parse(fs.readFileSync(arg('inventory'), 'utf8')).units : [];
    const textUnits = invUnits.filter((u) => u.observable === 'text' && u.text && u.text.length >= 2 && pg.components.includes(u.file));
    const openOnce = (click) => slots.run(async () => {
      const context = await newContext(true); const page = await context.newPage();
      const extra = []; const blocked = [];
      await page.route('**/*', async (r) => {
        const req = r.request(); if (!isApi(req)) return r.fallback();
        const k = keyOf(req); const seed = seeds[k];
        // seeds.json keeps only two rows of every list. That is fine for a marked response, but an unmarked one
        // (menu, routes) must be complete or pages disappear: let the dev server answer it.
        if (seed && req.method() === 'GET' && !markedKeys.has(k)) return r.fallback();
        if (seed) return r.fulfill({ status: seed.status || 200, contentType: 'application/json', body: JSON.stringify(bodies[k]) });
        if (req.method() !== 'GET') { blocked.push(k); return r.fulfill({ status: 200, contentType: 'application/json', body: '{}' }); }
        extra.push(k); return r.fallback();
      });
      const res = { ok: true };
      // a marked or clicked page can end in an endless loop and never answer: give every open a hard limit
      let timer; const limit = new Promise((resolve) => { timer = setTimeout(() => resolve('hung'), 60000); });
      const work = (async () => {
        try {
          const idle = network(page);
          if (adaptive) await observe(page);
          await page.goto(cfg.base + route, { waitUntil: 'domcontentloaded', timeout: 45000 });
          await settlePage(page, idle, cfg, { adaptive, probe: true });
          res.finalUrl = page.url();
          const before = await page.evaluate(scanInPage, OVERLAY);
          res.before = before.found; res.unitsBefore = before.units; res.textBefore = before.text;
          if (fast && !click && table.size) {
            res.available = await page.locator(targets).evaluateAll((els) => els
              .filter((el) => !el.closest(':disabled,[aria-disabled=true]'))
              .map((el) => el.textContent.replace(/\s+/g, '')));
          }
          if (click) {
            const esc = click.label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            const re = new RegExp(`^\\s*${/^[一-龥]{2}$/.test(click.label) ? `${esc[0]}\\s*${esc[1]}` : esc.replace(/\s+/g, '\\s*')}\\s*$`);
            const n0 = extra.length + blocked.length;
            const target = page.locator(targets).filter({ hasText: re }).first();
            await target.click({ timeout: 3000 });
            await settlePage(page, idle, cfg, { adaptive, probe: true, action: true });
            const after = await page.evaluate(scanInPage, OVERLAY);
            res.after = after.found; res.overlays = after.overlays - before.overlays; res.unitsAfter = after.units; res.textAfter = after.text;
            res.requests = [...extra, ...blocked].slice(n0);
          }
        } catch (e) { res.ok = false; res.error = String(e).split('\n')[0].slice(0, 120); }
      })();
      if (await Promise.race([work, limit]) === 'hung') { res.ok = false; res.error = 'page stopped responding'; }
      clearTimeout(timer);
      const closeLimit = new Promise((resolve) => { timer = setTimeout(resolve, 5000); });
      await Promise.race([context.setOffline(true).then(() => context.close()), closeLimit]);
      clearTimeout(timer);
      return res;
    });
    // self-check: the marked page must still show the content blocks of the unmarked page. If it does not,
    // retry without marking identifier-like fields; if it still does not, the page is reported as not healthy
    // and nobody may conclude "this field is not shown" from it.
    build('plain');
    let ref = await openOnce(null);
    const observed = JSON.parse(fs.readFileSync(path.join(path.dirname(seedDirs[route]), 'report.json'), 'utf8'));
    if (fromRecord) {
      if (!observed.stable || !observed.baselineUnits?.length || !validReference(ref, observed)) {
        console.log('recorded login could not reproduce the reference page; logging in again');
        await login();
        ref = await openOnce(null);
      } else console.log('verified recorded login on reference page');
    }
    const referenceOK = validReference(ref, observed);
    const refUnits = ref.unitsBefore || [];
    const healthyOf = (b) => b.ok && b.finalUrl === ref.finalUrl && refUnits.filter((u) => !(b.unitsBefore || []).includes(u)).length <= Math.floor(refUnits.length * 0.1);
    build('all'); let base = await openOnce(null); let marking = 'all text fields';
    if (referenceOK && !healthyOf(base)) { build('all', ID_LIKE); base = await openOnce(null); marking = 'text fields except identifier-like ones'; }
    const healthy = referenceOK && healthyOf(base);
    console.log(`${route}  marked ${table.size} fields (${marking}); page healthy=${healthy} (${(base.unitsBefore || []).length} of ${refUnits.length} blocks of the unmarked page)`);
    const baseSet = new Set((base.before || []).map((x) => x.marker));
    const results = [];
    const open = new Set([...table.values()].filter((f) => !(base.before || []).some((x) => table.get(x.marker) === f)));
    let skippedClicks = 0;
    const filtered = [];
    const eligible = fast ? clicks.filter((c) => {
      const reason = !probeEntry(c) ? 'low-yield' :
        base.available && !base.available.includes(c.label.replace(/\s+/g, '')) ? 'unavailable' : null;
      if (reason) filtered.push({ ...c, reason });
      return !reason;
    }) : clicks;
    for (const c of healthy ? eligible.slice(0, max) : []) {
      if (!verifyAll && open.size === 0) { skippedClicks += 1; continue; }
      const r = await openOnce(c);
      const fresh = new Map();
      // new = not visible before the click, or now visible inside an overlay where it was not before
      const beforeKey = new Set((r.before || []).map((b) => `${b.marker}|${b.overlay}`));
      for (const x of r.after || []) if (!beforeKey.has(`${x.marker}|${x.overlay}`) && (x.overlay || !baseSet.has(x.marker))) { const k = table.get(x.marker); const old = fresh.get(k); fresh.set(k, { field: k, kind: x.kind, overlay: x.overlay, units: [...new Set([...(old ? old.units : []), ...x.units])], files: [...new Set([...(old ? old.files : []), ...x.files])] }); }
      // content blocks that this click brings on screen: marked elements, and messages recognised by their text
      const unitsShown = (r.unitsAfter || []).filter((u) => !(r.unitsBefore || []).includes(u));
      for (const u of textUnits) if (r.textAfter && r.textAfter.includes(u.text) && !(r.textBefore || '').includes(u.text)) unitsShown.push(u.id);
      for (const f of fresh.keys()) open.delete(f);
      results.push({ ...c, ok: r.ok, error: r.error, opensOverlay: (r.overlays || 0) > 0, requests: r.requests || [], unitsShown, newFields: [...fresh.values()] });
      console.log(`${route}  [${c.label}] ${r.ok ? `overlay=${(r.overlays || 0) > 0} new fields=${fresh.size} requests=${(r.requests || []).length}` : `FAILED ${r.error}`}`);
    }
    out[route] = { unitsAtStart: base.unitsBefore || [], trusted: trusted ? trusted.size : 0, skippedClicks, filtered, healthy, marking, marked: table.size, markedFields: [...new Set(table.values())].sort(), startFields: Object.values((base.before || []).reduce((m, x) => { const k = table.get(x.marker); const o = m[k] || (m[k] = { field: k, units: [], files: [] }); o.units = [...new Set([...o.units, ...x.units])]; o.files = [...new Set([...o.files, ...x.files])]; return m; }, {})), baseOk: base.ok, visibleAtStart: [...new Set((base.before || []).map((x) => table.get(x.marker)))].sort(), clicksFound: clicks.length, clicks: results };
  };
  await Promise.all(Object.entries(graph.pages).map(probePage));
  // pages finish in any order: the result lists them in the order of the graph
  for (const route of Object.keys(graph.pages)) if (out[route]) { const v = out[route]; delete out[route]; out[route] = v; }
  await browser.close();

  // compare with the links that could not be checked on the initial page
  let summary = null;
  if (arg('flow')) {
    const flow = JSON.parse(fs.readFileSync(arg('flow'), 'utf8'));
    // traced: links found by following the code. seen = the field is on screen (at start or after one click);
    // notSeen = the field was marked and never showed up (a likely false link); notMarkable = numbers, dates, booleans, lists.
    summary = { traced: { links: 0, trusted: 0, seen: 0, notSeen: 0, notMarkable: 0 }, afterEvent: { links: 0, confirmed: 0 }, nameOnly: { links: 0, confirmed: 0 }, details: [] };
    // with the content inventory, a field confirms a decision only when it shows up inside the block of
    // the template (dialog, drawer, branch) that contains the decision
    const units = arg('inventory') ? JSON.parse(fs.readFileSync(arg('inventory'), 'utf8')).units : null;
    const inside = (file, lines, f) => {
      // the element must be rendered by the decision's component ...
      if ((f.files || []).length && !f.files.some((x) => x === file || x.endsWith(`/${file}`))) return false;
      if (!units) return true;
      // ... and, when that component has marked blocks around the element, by the block that holds the decision
      const mine = units.filter((u) => (f.units || []).includes(u.id) && u.file === file);
      return !mine.length || mine.some((u) => lines.some((l) => l >= u.line && l <= (u.endLine || u.line)));
    };
    for (const c of Object.values(flow.components)) for (const d of c.decisions || []) for (const route of c.pages) {
      if (!out[route]) continue;
      const lines = (d.members || []).map((m) => m.line);
      const shown = new Map(); for (const k of out[route].clicks) for (const f of k.newFields) if (inside(c.file, lines, f)) shown.set(f.field, k.label);
      const start = new Set(out[route].visibleAtStart);
      for (const f of out[route].startFields || []) if (inside(c.file, lines, f) && !shown.has(f.field)) shown.set(f.field, '(page start)');
      const everSeen = new Set([...start, ...out[route].clicks.flatMap((k) => k.newFields.map((f) => f.field))]);
      const markedSet = new Set(out[route].markedFields || []);
      for (const x of ((d.flow || {})[route] || []).filter((y) => y.verified && !y.afterEvent)) {
        const f = `${x.endpoint} ${x.path}`;
        const verdict = everSeen.has(f) ? 'seen' : markedSet.has(f) ? 'notSeen' : verifyAll ? 'notMarkable' : 'trusted';
        summary.traced.links += 1; summary.traced[verdict] += 1;
        if (verdict === 'notSeen') summary.details.push({ decision: d.id, route, kind: 'traced', fields: d.fields, candidates: [f], confirmedBy: null, markedAtAll: true });
      }
      const ev = ((d.flow || {})[route] || []).filter((x) => x.verified && x.afterEvent).map((x) => `${x.endpoint} ${x.path}`);
      const nm = d.linkedBy && d.linkedBy.startsWith('name only') ? ((d.decidedBy || {})[route] || []) : [];
      for (const [kind, list] of [['afterEvent', ev], ['nameOnly', nm]]) {
        if (!list.length) continue;
        summary[kind].links += 1;
        const hit = list.find((x) => shown.has(x));
        if (hit) summary[kind].confirmed += 1;
        summary.details.push({ decision: d.id, route, kind, label: d.linkedBy, fields: d.fields, candidates: list.slice(0, 3), confirmedBy: hit ? (shown.get(hit) === '(page start)' ? `shown when the page opens: ${hit}` : `click "${shown.get(hit)}" shows ${hit}`) : null, markedAtAll: list.some((x) => [...shown.keys()].includes(x) || start.has(x)) });
      }
    }
  }
  fs.writeFileSync(arg('out'), JSON.stringify({ summary, pages: out }, null, 1) + '\n');
  if (summary) console.log(JSON.stringify({ traced: summary.traced, afterEvent: summary.afterEvent, nameOnly: summary.nameOnly }));
}

module.exports = { validReference };
if (require.main === module) main().catch((e) => { console.error(e); process.exit(1); });
