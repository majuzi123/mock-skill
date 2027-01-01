#!/usr/bin/env node
'use strict';

require('./project-temp');

// 动态确认：把静态分析给出的“候选”逐个放到真实前端里渲染，和正常情况对比，得到页面状态。
//   1. 正常打开页面，录下每个接口的返回，作为底稿。
//   2. 之后每次打开，所有接口都用底稿回放（保证可重复），只对目标接口做一处修改。
//   3. 比较两次渲染是否“一样”，三项都相同才算一样：
//      页面结构（元素和类名，重复的兄弟节点折叠）、页面上的全部文字、整页截图的像素。
//      截图时冻结动画；正常情况先截两次，两次之间自己会变的区域（时钟、轮播等）之后不参与比较。
//      和正常情况一样 → 不是新状态；和别的候选一样 → 合并；否则是一个新状态。
//
//   node explore.js --config <项目配置.json> [--out 目录] [--pages /a,/b]
//
// 项目配置：{ "base": "http://localhost:5314/#", "login": {"url": "...", "steps": [{"fill": [选择器, 值]}, {"click": 选择器}], "wait": 毫秒},
//            "apiPrefix": ["/dev-api", "/api"], "stubs": {"GET /x": {...}}, "pages": ["/table/complex-table"] }

const fs = require('fs');
const HANG_MS = Number(process.env.EXPLORE_HANG_MS) || 150000; // hard limit for one page open
const SELF_WATCH_MS = 7000; // how long the normal page is watched for content that changes on its own (looked at every half second)
const path = require('path');
const { queue, network, observe, settlePage, retryWatch, assetCache, groupBudget, deadlineReserve, groupOrder, virtualClock, advance, settleVirtual } = require('./render-control');
const v8 = require('node:v8');
const { createHash } = require('node:crypto');
const { replay, targetState } = require('./function-runtime');
const prefix = require('./function-prefix');
const { observeUX } = require('./ux-observe');
const commitProbe = require('./commit-evidence');
const { chromium } = require('playwright-core');

const { serialize, inlineHtml, snapshotIssues } = require('./freeze');
const { checksInPage, newProblems } = require('./page-checks');
// the candidate lets a request fail or never return (an error status, an aborted or pending request)
const THEN_PER_PAGE = 12;
const followups = require('./action-followups');
// the success answer of the project without its content: the first recorded object, its lists and objects set to null
const envelopeOf = (seeds) => {
  for (const s of seeds.values()) if (s.status === 200 && s.json && typeof s.json === 'object' && !Array.isArray(s.json)) return Object.fromEntries(Object.entries(s.json).map(([k, v]) => [k, v !== null && typeof v === 'object' ? null : v]));
  return {};
};
const failsARequest = (c) => { const m = c && c.mutate; const bad = (x) => !!x && (Number(x.status) >= 400 || x.abort || x.kind === 'pending' || x.kind === 'abort'); return bad(m) || (c && c.respond || []).some(bad) || !!(c && c.change && Number(c.change.status) >= 400); };
const { CELL, signatureInPage, similarity } = require('./shot-sim');

function args() {
  const out = {};
  const a = process.argv.slice(2);
  for (let i = 0; i < a.length; i += 1) if (a[i].startsWith('--')) { out[a[i].slice(2)] = a[i + 1] && !a[i + 1].startsWith('--') ? a[++i] : true; }
  return out;
}

// 在浏览器里执行：生成结构指纹。
// volatile: unit ids of content that changes on its own (see selfChangingInPage). "out": left out of structure and text.
// "look": only its classes and styles change, so its text and its elements (without their classes) still count.
function fingerprintInPage(volatile) {
  const out$ = new Set((volatile && volatile.out) || []);
  const look$ = new Set((volatile && volatile.look) || []);
  const among = (set, el) => set.size && el.hasAttribute('data-u') && el.getAttribute('data-u').split(' ').some((id) => set.has(id));
  const isVolatile = (el) => among(out$, el);
  const SKIP = new Set(['SCRIPT', 'STYLE', 'LINK', 'META', 'NOSCRIPT', 'TEMPLATE', 'BR', 'PATH', 'G', 'DEFS', 'CIRCLE', 'RECT', 'LINE', 'POLYGON', 'USE']);
  const lines = [];
  // An animation that repeats forever (a pulsing dot, a spinner) never comes to rest, so what is read from the page
  // depends on the moment: an element whose opacity passes through 0 was in the structure in one capture and not in the
  // next. Such animations are held at their start while the page is read and continue afterwards. The screenshot does
  // the same through the browser (animations: 'disabled').
  const endless = (document.getAnimations ? document.getAnimations() : []).filter((x) => x.playState === 'running' && x.effect && x.effect.getComputedTiming().iterations === Infinity).map((x) => ({ x, at: x.currentTime }));
  for (const { x } of endless) { x.pause(); x.currentTime = 0; }
  // A message (toast) is on the page for a few seconds only. Whether it is still there when the state is captured
  // depends on how long the page took, so the same candidate gave a different state from one run to the next.
  // A state is therefore told apart by which messages were shown at any time, not by the ones left on the page:
  // their elements are left out of the structure and the text, their boxes out of the screenshot comparison.
  const MESSAGE = '.el-message, .el-notification, .ant-message-notice, .t-message';
  const isMessage = (el) => el.matches(MESSAGE);
  // 只看用户看得见的元素，标准和点击环节一致：不显示、隐藏、完全透明的整棵子树都不算；
  // 自身尺寸为零的元素不记入结构，但继续往下看（它的子元素可能溢出显示）。
  const hiddenTree = (el) => {
    const st = getComputedStyle(el);
    return st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse' || Number(st.opacity) === 0;
  };
  const hasBox = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const visible = (el) => !hiddenTree(el);
  const shape = (el) => (visible(el) ? `${el.tagName.toLowerCase()}(${[...el.children].map(shape).filter(Boolean).join(',')})` : '');
  const walk = (el, depth) => {
    if (SKIP.has(el.tagName.toUpperCase()) || !visible(el) || isMessage(el)) return '';
    const cls = [...el.classList].filter((c) => !/^(hover|focus|is-focus|is-hover|current-row|hover-row)/.test(c)).sort().join('.');
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    const flags = `${own ? 'T' : ''}${el.disabled ? 'D' : ''}`;
    if (isVolatile(el)) return `${el.tagName.toLowerCase()}|V`;
    if (among(look$, el)) return `${el.tagName.toLowerCase()}|L${shape(el)}`;
    const key = `${el.tagName.toLowerCase()}${cls ? `.${cls}` : ''}${flags ? `|${flags}` : ''}`;
    if (el.tagName.toUpperCase() === 'SVG' || el.tagName.toUpperCase() === 'CANVAS') return key;
    const kids = [];
    for (const child of el.children) { const k = walk(child, depth + 1); if (k) kids.push(k); }
    if (!hasBox(el)) return kids.join(',');
    const folded = [];
    for (const k of kids) { if (folded.length && folded[folded.length - 1].k === k) folded[folded.length - 1].n += 1; else folded.push({ k, n: 1 }); }
    return `${key}${folded.length ? `(${folded.map((f) => (f.n > 1 ? `${f.k}*` : f.k)).join(',')})` : ''}`;
  };
  const flat = (el, out) => {
    if (SKIP.has(el.tagName.toUpperCase()) || !visible(el) || isMessage(el)) return;
    const cls = [...el.classList].sort().join('.');
    if (hasBox(el)) out.push(`${el.tagName.toLowerCase()}${cls ? `.${cls}` : ''}`);
    if (el.tagName.toUpperCase() === 'SVG' || isVolatile(el) || among(look$, el)) return;
    for (const child of el.children) flat(child, out);
  };
  const tree = walk(document.body, 0);
  flat(document.body, lines);
  // 页面上的浮层提示（消息、通知）单独记一份文字，方便人看
  const toasts = [...document.querySelectorAll('.el-message, .el-notification, .el-message-box, .ant-message-notice, .t-message')].map((e) => e.innerText.trim().slice(0, 80));
  let text = document.body.innerText.replace(/\s+/g, ' ').trim();
  const messageBoxes = [];
  for (const el of document.querySelectorAll(MESSAGE)) {
    // a message that is fading out is no longer visible, but its text is still part of the page text
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (t) text = text.replace(t, '').replace(/\s+/g, ' ').trim();
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) messageBoxes.push({ x0: Math.floor(r.left + window.scrollX), y0: Math.floor(r.top + window.scrollY), x1: Math.ceil(r.right + window.scrollX), y1: Math.ceil(r.bottom + window.scrollY) });
  }
  if (out$.size) for (const el of document.querySelectorAll('[data-u]')) {
    const t = isVolatile(el) && visible(el) ? (el.innerText || '').replace(/\s+/g, ' ').trim() : '';
    if (t) text = text.replace(t, '').replace(/\s+/g, ' ').trim();
  }
  // 内容清单的标记：哪些打了 data-u 的内容现在是用户看得见的。
  // display: contents 的元素自己不生成布局盒，但子元素就在屏幕上，不能因此判为隐藏。
  const hiddenBetween = (node, root) => {
    for (let p = node; p && p !== root; p = p.parentElement) if (hiddenTree(p)) return true;
    return false;
  };
  const laidOut = (el) => {
    const box = el.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && (el.checkVisibility ? el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) : true);
  };
  const renderedUnit = (el) => {
    if (!visible(el)) return false;
    if (laidOut(el)) return true;
    if (getComputedStyle(el).display !== 'contents') return false;
    for (let p = el.parentElement; p && p !== document.documentElement; p = p.parentElement) if (hiddenTree(p)) return false;
    const texts = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = texts.nextNode(); node; node = texts.nextNode()) {
      if (!node.textContent.trim() || hiddenBetween(node.parentElement, el)) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      if ([...range.getClientRects()].some((box) => box.width > 0 && box.height > 0)) return true;
    }
    return [...el.querySelectorAll('*')].some((child) => !hiddenBetween(child, el) && laidOut(child));
  };
  const seen = new Set();
  for (const el of document.querySelectorAll('[data-u]')) {
    if (renderedUnit(el)) for (const id of el.getAttribute('data-u').split(' ')) seen.add(id);
  }
  // 浮层里的文字（提示、通知、确认框）单独取全，用来对上脚本里弹出的提示
  const overlayText = [...document.querySelectorAll('.el-message, .el-notification, .el-message-box, .el-popconfirm, .el-popper, .el-popover, .el-tooltip__popper')].filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && (e.checkVisibility ? e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) : true); }).map((e) => e.innerText).join(' ');
  const toastsEver = (window.__uxMsgs || []).slice();
  const shown = [...new Set(toastsEver)].sort();
  for (const { x, at } of endless) { x.currentTime = at; x.play(); }
  return { tree, lines, toasts, toastsEver, messageBoxes, textLen: text.length, text: text.slice(0, 200), fullText: shown.length ? `${text}\n[messages shown] ${shown.join(' | ')}` : text, units: [...seen], overlayText };
}

// Content that changes on its own: a carousel, a clock, a countdown. Two opens of the same page then differ
// only by the moment they were captured. Called on a page that has settled, first to remember it and then
// repeatedly over some seconds with nothing sent to it in between: the marked units whose text or classes
// differed at any of those moments are returned (innermost only). Sampling matters: a carousel of two
// items is back at its first item after two turns.
function selfChangingInPage(first) {
  const textOf = (el) => (el.innerText === undefined ? el.textContent || '' : el.innerText).replace(/\s+/g, ' ').trim(); // an svg element has no innerText
  const hidden = (el) => { const st = getComputedStyle(el); return st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse' || Number(st.opacity) === 0; };
  const shape = (el) => (hidden(el) ? '' : `${el.tagName.toLowerCase()}(${[...el.children].map(shape).filter(Boolean).join(',')})`);
  const sig = (el) => ({ text: textOf(el), shape: shape(el), look: [el, ...el.querySelectorAll('*')].map((x) => `${x.getAttribute('class') || ''};${x.getAttribute('style') || ''}`).join('|') });
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  if (first) { window.__uxSelf = new Map([...document.querySelectorAll('[data-u]')].filter(shown).map((el) => [el, sig(el)])); window.__uxSelfChanged = new Map(); return []; }
  if (!window.__uxSelf) throw new Error('the page was not remembered');
  for (const [el, before] of window.__uxSelf) {
    if (!el.isConnected) continue;
    const now = sig(el);
    if (now.text === before.text && now.shape === before.shape && now.look === before.look) continue;
    const was = window.__uxSelfChanged.get(el) || { content: false, after: now.text };
    window.__uxSelfChanged.set(el, { content: was.content || now.text !== before.text || now.shape !== before.shape, after: now.text !== before.text ? now.text : was.after });
  }
  const changed = [...window.__uxSelfChanged].filter(([el]) => el.isConnected);
  const total = document.body.innerText.replace(/\s+/g, ' ').trim().length;
  return changed.filter(([el]) => !changed.some(([other]) => other !== el && el.contains(other))).map(([el, how]) => {
    const r = el.getBoundingClientRect();
    const before = window.__uxSelf.get(el).text;
    return { units: el.getAttribute('data-u').split(' '), before: before.slice(0, 80), after: how.after.slice(0, 80),
      // "content": its text or the elements in it change, so nothing of it can be compared;
      // "look": only classes and styles change (which item of a carousel is the current one), its text and elements still count
      changes: how.content ? 'content' : 'look',
      box: { x0: Math.floor(r.left + window.scrollX), y0: Math.floor(r.top + window.scrollY), x1: Math.ceil(r.right + window.scrollX), y1: Math.ceil(r.bottom + window.scrollY) },
      // a unit that holds much of the page is not left out: that would hide real differences
      small: Math.max(how.after.length, before.length) <= Math.max(200, total * 0.2) };
  });
}

// 在一个空白页里比较两张截图。返回不同像素的占比和它们所在的矩形。ignore 是不参与比较的矩形列表。
async function pixelDiff(helper, a, b, ignore) {
  if (!a || !b) return { ratio: 1, box: null, sizeDiffers: true };
  if (a.equals(b)) return { ratio: 0, box: null, sizeDiffers: false };
  return helper.evaluate(async ([x, y, skip]) => {
    const load = (b64) => new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = `data:image/png;base64,${b64}`; });
    const [ia, ib] = await Promise.all([load(x), load(y)]);
    if (ia.width !== ib.width || ia.height !== ib.height) return { ratio: 1, box: null, sizeDiffers: true, sizes: [ia.width, ia.height, ib.width, ib.height] };
    const data = (im) => { const c = document.createElement('canvas'); c.width = im.width; c.height = im.height; const g = c.getContext('2d'); g.drawImage(im, 0, 0); return g.getImageData(0, 0, im.width, im.height).data; };
    const da = data(ia); const db = data(ib);
    const w = ia.width; const h = ia.height;
    const skipped = (px, py) => skip.some((r) => px >= r.x0 && px <= r.x1 && py >= r.y0 && py <= r.y1);
    let n = 0; let x0 = w; let y0 = h; let x1 = -1; let y1 = -1;
    for (let py = 0; py < h; py += 1) for (let px = 0; px < w; px += 1) {
      const i = (py * w + px) * 4;
      if (Math.abs(da[i] - db[i]) + Math.abs(da[i + 1] - db[i + 1]) + Math.abs(da[i + 2] - db[i + 2]) <= 24) continue;
      if (skip.length && skipped(px, py)) continue;
      n += 1; if (px < x0) x0 = px; if (px > x1) x1 = px; if (py < y0) y0 = py; if (py > y1) y1 = py;
    }
    return { ratio: n / (w * h), pixels: n, box: n ? { x0, y0, x1, y1 } : null, sizeDiffers: false };
  }, [a.toString('base64'), b.toString('base64'), ignore || []]);
}

function hash(s) { let h = 5381; for (let i = 0; i < s.length; i += 1) h = ((h * 33) ^ s.charCodeAt(i)) >>> 0; return h.toString(16); }

function diffSize(a, b) {
  const count = new Map();
  for (const x of a) count.set(x, (count.get(x) || 0) + 1);
  for (const x of b) count.set(x, (count.get(x) || 0) - 1);
  let removed = 0; let added = 0;
  for (const v of count.values()) { if (v > 0) removed += v; else added -= v; }
  return { removed, added, ratio: Number(((removed + added) / Math.max(1, a.length)).toFixed(3)) };
}

// 在一份返回里找出所有数组的位置（最多 4 层）
function arrayPaths(body, prefix = '', depth = 0, out = []) {
  if (depth > 4 || body === null || typeof body !== 'object') return out;
  if (Array.isArray(body)) { if (body.length) out.push(prefix); return out; }
  for (const key of Object.keys(body)) arrayPaths(body[key], prefix ? `${prefix}.${key}` : key, depth + 1, out);
  return out;
}

// 清空一个列表时，连带把它旁边表示“总数”的数字字段改成 0。
// 真实后端不会返回“列表为空但总数是 100”，只改列表会造出假问题。
function emptyList(body, p) {
  const copy = setPath(body, p, []);
  const keys = p ? p.split('.') : [];
  let parent = copy;
  for (let i = 0; i < keys.length - 1; i += 1) parent = parent[keys[i]];
  const linked = [];
  if (keys.length && parent && typeof parent === 'object' && !Array.isArray(parent)) {
    for (const k of Object.keys(parent)) if (typeof parent[k] === 'number' && /total|count|^size$|records$/i.test(k) && !/page(size|num|index|no)|current/i.test(k)) { parent[k] = 0; linked.push(k); }
  }
  return { body: copy, linked };
}

function setPath(body, p, value) {
  const copy = JSON.parse(JSON.stringify(body));
  if (!p) return value;
  const keys = p.split('.');
  let cur = copy;
  for (let i = 0; i < keys.length - 1; i += 1) { if (cur === null || typeof cur !== 'object' || !(keys[i] in cur)) return undefined; cur = cur[keys[i]]; }
  if (cur === null || typeof cur !== 'object') return undefined;
  cur[keys[keys.length - 1]] = value;
  return copy;
}
const hasPath = (body, p) => { let cur = body; for (const k of p.split('.')) { if (cur === null || typeof cur !== 'object' || !(k in cur)) return false; cur = cur[k]; } return true; };

// Query parameters (including those in hash routers) may change during a search.
function pageKey(url) {
  const { origin, pathname, hash } = new URL(url);
  const route = /^#!?\//.test(hash) ? hash.split(/[?]/, 1)[0] : '';
  return origin + pathname + route;
}

async function main() {
  const opt = args();
  const freezeTimeoutMs = Math.max(1, Number(opt['freeze-timeout-ms']) || Number(process.env.EXPLORE_FREEZE_MS) || 5000);
  if (opt['risk-stop'] || opt['light-explore']) opt['request-activity'] = true;
  const profile = opt['profile-render'] ? require('./render-profile').profiler() : null;
  // The surrounding pipeline has a hard 600s watchdog. Leave one maximum
  // browser-open window after the soft cutoff so the last admitted group can
  // finish and be summarized instead of being killed mid-replay.
  const depthSeconds = Number(opt['depth-seconds']) || 0;
  const admit = groupBudget(depthSeconds, undefined, deadlineReserve(depthSeconds, 600000, HANG_MS));
  const expired = {};
  const cfg = JSON.parse(fs.readFileSync(opt.config, 'utf8'));
  const outDir = path.resolve(opt.out || 'explore-out');
  fs.mkdirSync(outDir, { recursive: true });
  const pages = opt.pages ? String(opt.pages).split(',') : cfg.pages;
  const isApi = (req) => ['xhr', 'fetch'].includes(req.resourceType()) && !/\.(js|ts|vue|css|map|svg|png|json5?|woff2?|ttf|eot|otf|ico|gif|jpe?g|webp)(\?|$)/.test(new URL(req.url()).pathname.replace(/\.json$/, cfg.jsonIsApi ? '' : '.json'))
    && !/sockjs|__vite|hot-update/.test(req.url());
  const keyOf = (req) => `${req.method()} ${new URL(req.url()).pathname}`;
  const fast = !!opt.fast;
  const adaptive = fast && cfg.adaptiveWait !== false;
  // time inside the page moved by the tool (see virtualClock); the recording keeps real time
  const virtual = adaptive;
  const CLOCK_AT = Date.now();
  const jobs = Math.max(1, Math.floor(Number(opt.jobs) || 4));
  const scheduler = queue(fast ? jobs : Math.max(2, jobs));
  const paths = opt['adaptive-paths'] ? JSON.parse(fs.readFileSync(opt['adaptive-paths'], 'utf8')) : null;
  const external = opt.candidates ? JSON.parse(fs.readFileSync(opt.candidates, 'utf8')) : null;
  let externalDeduped = 0;
  if (external) for (const [route, list] of Object.entries(external)) {
    if (!Array.isArray(list)) continue;
    const byExecution = new Map();
    const unique = [];
    for (const item of list) {
      const { id, source, why, target, ...execution } = item || {};
      const key = JSON.stringify(execution);
      if (byExecution.has(key)) {
        const prior = byExecution.get(key);
        prior._mergedIds = [...new Set([...(prior._mergedIds || [prior.id]), id].filter(Boolean))];
        prior.target = [...new Set([...(String(prior.target || '').split(/\s+/).filter(Boolean)), ...(String(target || '').split(/\s+/).filter(Boolean))])].join(' ') || null;
        externalDeduped += 1;
      } else {
        const copy = { ...item };
        copy._mergedIds = [id].filter(Boolean);
        byExecution.set(key, copy);
        unique.push(copy);
      }
    }
    external[route] = unique;
  }
  const slugOf = (route) => route.replace(/[^\w]+/g, '_').replace(/^_|_$/g, '') || 'root';
  if (new Set(pages.map(slugOf)).size !== pages.length) throw new Error('Two routes share an output directory');
  const skipped = [];
  const active = pages.filter((route) => {
    if (!fast || !external || !opt['no-checklist']) return true;
    if (external[route] != null && !Array.isArray(external[route])) throw new Error('Expected a candidate list for ' + route);
    if (external[route]?.length) return true;
    // Review discovers per-page reports by scanning the directory, including on reruns.
    fs.rmSync(path.join(outDir, slugOf(route), 'report.json'), { force: true });
    skipped.push(route);
    return false;
  });
  const retries = retryWatch();
  const assets = fast && !opt['no-asset-cache'] ? assetCache(new URL(cfg.base).origin) : null;
  const metrics = { skipped, reused: [], jobs, adaptive, omittedSnapshots: 0, reusedStepShots: 0, guardedSubmits: 0, matchedRecordings: [], externalDeduped };
  const functionalOnly = fast && opt['no-checklist'] && external &&
    active.every((route) => external[route].every((c) => c.scenario));
  const lean = functionalOnly && !!opt['step-evidence'];
  // When every scenario already fits in a browser slot, a failed shared
  // attempt would serialize the fallback without relieving queue pressure.
  const shareRetries = lean && virtual && paths && !opt['depth-seconds'] && !opt['no-prefix-reuse']
    && active.reduce((count, route) => count + external[route].length, 0) > jobs;
  const save = (report) => {
    if (profile) fs.writeFileSync(path.join(outDir, 'timing.json'), JSON.stringify(profile.report(), null, 2) + '\n');
    if (opt['depth-seconds']) metrics.skippedByBudget = expired;
    // endpoints whose injected failure the project answered by sending the request again, with the longest pause (ms) and the number of retries seen
    if (assets) metrics.assets = assets.stats;
    metrics.retried = Object.fromEntries([...retries.learned].filter(([, r]) => r.gap));
    fs.writeFileSync(path.join(outDir, 'report.json'), JSON.stringify(report, null, 2) + '\n');
    fs.writeFileSync(path.join(outDir, 'performance.json'), JSON.stringify({ ...metrics, ...scheduler.stats }, null, 2) + '\n');
  };
  if (!active.length) return save([]);
  // 内容清单（content-inventory.js 的产出）：有它时，每次渲染都记录哪些内容显示出来了
  const inventory = opt.inventory ? JSON.parse(fs.readFileSync(opt.inventory, 'utf8')).units : [];
  const normalizeComponent = (value) => String(value || '').replace(/[-_]/g, '').toLowerCase();
  const fileStem = (file) => {
    const name = path.basename(file, '.vue');
    return normalizeComponent(name === 'index' ? path.basename(path.dirname(file)) : name);
  };
  // A self-closing wrapper such as <UserImportDialog data-u="u629"> has no child in the parent where the mark can be
  // mirrored. If the wrapper's component file is unique and one of that component's own marked units is visible, that
  // unit is concrete DOM evidence that the wrapper was mounted. This does not trust target claims or candidate text.
  const inventoryByStem = new Map();
  for (const unit of inventory) {
    if (!unit.file || !unit.file.endsWith('.vue')) continue;
    const stem = fileStem(unit.file);
    if (!inventoryByStem.has(stem)) inventoryByStem.set(stem, new Map());
    const files = inventoryByStem.get(stem);
    if (!files.has(unit.file)) files.set(unit.file, new Set());
    files.get(unit.file).add(unit.id);
  }
  const componentWitnesses = new Map();
  const componentUses = new Map();
  for (const unit of inventory) {
    if (unit.observable !== 'marker' || !unit.tag || !/[A-Z-]/.test(unit.tag)) continue;
    const name = normalizeComponent(unit.tag);
    componentUses.set(name, (componentUses.get(name) || 0) + 1);
  }
  for (const target of inventory) {
    if (target.observable !== 'marker' || !target.tag || !/[A-Z-]/.test(target.tag)) continue;
    const files = inventoryByStem.get(normalizeComponent(target.tag));
    if (!files || files.size !== 1) continue;
    // The same component can be mounted in several source locations. A child
    // marker from one instance cannot prove which of those wrappers is shown,
    // so indirect evidence is only safe for a single recorded usage.
    if (componentUses.get(normalizeComponent(target.tag)) !== 1) continue;
    const [file, ids] = [...files.entries()][0];
    const witnesses = new Set([...ids].filter((id) => id !== target.id));
    if (witnesses.size) componentWitnesses.set(target.id, { file, witnesses, parent: target.parent || null });
  }
  // 靠文字认出来的内容：脚本里弹出的提示，以及被组件库挪走的气泡（标记带不过去）
  const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const messageUnits = inventory.filter((u) => u.observable === 'text' && (u.text || u.pattern)).map((u) => ({ id: u.id, re: new RegExp((u.pattern && u.pattern.length ? u.pattern : [u.text]).map(esc).join('[\\s\\S]{0,60}?')) }));
  const visibilityOf = (fp) => {
    const out = new Set(fp.units || []);
    const evidence = {};
    for (const id of out) evidence[id] = { via: 'marker' };
    const hay = `${fp.overlayText || ''} ${(fp.toasts || []).join(' ')} ${(fp.toastsEver || []).join(' ')}`;
    for (const u of messageUnits) if (u.re.test(hay)) { out.add(u.id); evidence[u.id] = { via: 'message-text' }; }
    // Resolve wrappers after ordinary markers and messages; a loop also handles a wrapper around another wrapper.
    for (let pass = 0; pass < 4; pass += 1) {
      let changed = false;
      for (const [id, item] of componentWitnesses) {
        if (out.has(id)) continue;
        if (item.parent && !out.has(item.parent)) continue;
        const witness = [...item.witnesses].find((candidate) => out.has(candidate));
        if (!witness) continue;
        out.add(id);
        evidence[id] = { via: 'component-child', witness, file: item.file };
        changed = true;
      }
      if (!changed) break;
    }
    return { units: [...out].sort((a, b) => Number(a.slice(1)) - Number(b.slice(1))), evidence };
  };
  const unitsOf = (fp) => visibilityOf(fp).units;

  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome', headless: true });
  const helper = await (await browser.newContext()).newPage();
  const stubs = cfg.stubs || {};
  let storageState;
  // 每次打开页面都用一个全新的浏览器环境，并恢复登录后的状态：
  // 否则某个候选（例如让用户信息接口返回 403）把登录态清掉，会影响后面所有候选。
  const identities = {}; // name -> signed-in browser state of another account of the project
  const newContext = async (functional = false, replayOnly = false, as = storageState) => {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ...(as ? { storageState: as } : {}), ...(functional || replayOnly ? { serviceWorkers: 'block' } : {}) });
    // the error / warning layer a dev server draws over the page is not part of the product and must not catch clicks
    await ctx.addInitScript(() => {
      const hide = () => { if (!document.documentElement || document.getElementById('__ux_no_dev_overlay')) return; const st = document.createElement('style'); st.id = '__ux_no_dev_overlay'; st.textContent = '#webpack-dev-server-client-overlay, #rspack-dev-server-client-overlay, vite-error-overlay, vite-plugin-checker-error-overlay { display: none !important; pointer-events: none !important; }'; document.documentElement.appendChild(st); };
      hide(); document.addEventListener('DOMContentLoaded', hide);
    });
    if (functional) await ctx.addInitScript(observeUX);
    if (replayOnly) await ctx.addInitScript(() => {
      // Keep replay requests bound to this document. Chromium can detach a
      // keepalive fetch from Playwright's route as the target is destroyed.
      const fetch = window.fetch;
      window.fetch = function (input, init) {
        if (init?.keepalive || (input instanceof Request && input.keepalive)) {
          init = { ...init, keepalive: false };
        }
        return fetch.call(this, input, init);
      };
    });
    // messages (toasts) disappear after about 3 s; one shown while the page loads is gone before the state is captured.
    // Keep the text of every message that was ever on the page.
    await ctx.addInitScript(() => {
      const SEL = '.el-message, .el-notification, .ant-message-notice, .t-message';
      window.__uxMsgs = [];
      window.__functionMessages = [];
      const observed = new WeakMap(), ids = new WeakMap();
      let nextId = 0;
      const note = () => document.querySelectorAll(SEL).forEach((e) => {
        const t = (e.innerText || '').trim().slice(0, 80);
        if (t && observed.get(e) !== t) {
          observed.set(e, t);
          if (!ids.has(e)) ids.set(e, ++nextId);
          window.__functionMessages.push({ element: ids.get(e), step: window.__functionStep ?? -1, text: t, ms: Math.round(performance.now()) });
        }
        if (t && !window.__uxMsgs.includes(t)) window.__uxMsgs.push(t);
      });
      const start = () => new MutationObserver(note).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
      if (document.documentElement) start(); else document.addEventListener('DOMContentLoaded', start);
    });
    // 项目级的固定返回（没有后端的项目用它顶替登录、用户信息等接口）
    await ctx.route('**/*', async (route) => {
      const req = route.request();
      const k = keyOf(req);
      if (isApi(req) && stubs[k] !== undefined) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(stubs[k]) });
      if (replayOnly && !['GET', 'HEAD', 'OPTIONS'].includes(req.method())) {
        console.warn('Blocked unmocked replay write: ' + k);
        return route.abort('blockedbyclient');
      }
      if (functional && (isApi(req) || !['GET', 'HEAD'].includes(req.method()))) return route.abort('blockedbyclient');
      if (assets && assets.cacheable(req)) return assets.serve(route, Object.keys(identities).find((n) => identities[n] === as) || '');
      return route.fallback();
    });
    return ctx;
  };
  // The driver supplies a new private directory per invocation and source version.
  // Store the complete recording and its verified baseline together, never mix versions.
  const cacheDir = fast && opt['cache-dir'];
  if (cacheDir) fs.mkdirSync(cacheDir, { recursive: true, mode: 0o700 });
  const { sessionPath, readSession } = require('./session-cache');
  const session = sessionPath(cacheDir, cfg, opt.inventory);
  storageState = readSession(session);
  const setup = cfg.login?.steps || [];
  if (lean && !storageState && setup.length && setup.every((s) =>
      (s.storage || s.cookie) && Object.keys(s).every((k) => k === 'storage' || k === 'cookie')) &&
      new URL(cfg.login.url).origin === new URL(cfg.base).origin) {
    // These fixtures specify the entire login state. Playwright can install it
    // before the first navigation, without booting a second copy of the SPA.
    const ctx = await browser.newContext();
    const local = new Map();
    for (const step of setup) {
      if (step.cookie) await ctx.addCookies(step.cookie.map((c) => ({ url: cfg.login.url, ...c })));
      for (const [k, v] of Object.entries(step.storage || {})) local.set(k, typeof v === 'string' ? v : JSON.stringify(v));
    }
    storageState = await ctx.storageState();
    if (local.size) storageState.origins.push({ origin: new URL(cfg.login.url).origin,
      localStorage: [...local].map(([name, value]) => ({ name, value })) });
    await ctx.close();
    metrics.directStorage = true;
  }
  if (cfg.login && !storageState) {
    const context = await newContext();
    const p = await context.newPage();
    const idle = lean && network(p);
    await p.goto(cfg.login.url, { waitUntil: 'networkidle' }).catch(() => {});
    const loginUrl = p.url();
    for (const step of cfg.login.steps || []) {
      if (step.fill) await p.fill(step.fill[0], step.fill[1]);
      if (step.click) await p.click(step.click);
      if (step.storage) await p.evaluate((kv) => { for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, typeof v === 'string' ? v : JSON.stringify(v)); }, step.storage);
      if (step.cookie) await context.addCookies(step.cookie.map((c) => ({ url: cfg.login.url, ...c })));
    }
    const loginWait = cfg.login.wait || 2500;
    if (lean && setup.at(-1)?.click && loginWait > 1500) {
      const start = Date.now();
      while (Date.now() - start < loginWait) {
        await p.waitForTimeout(100);
        if (Date.now() - start >= 1500 && idle(700) && p.url() !== loginUrl &&
            new URL(p.url()).origin === new URL(cfg.base).origin &&
            await p.evaluate(() => !!document.body?.innerText.trim() && !document.querySelector('input[type=password]')).catch(() => false)) break;
      }
      metrics.loginWaitMs = Date.now() - start;
    } else await p.waitForTimeout(loginWait);
    storageState = await context.storageState();
    if (session) fs.writeFileSync(session, JSON.stringify(storageState), { mode: 0o600 });
    await context.close();
  }

  // Other accounts of the project ("identities": [{ name, login }], each login written like "login"): every page is
  // also opened as each of them. What such an account sees is decided by the backend, so the page is recorded again
  // for it and shown from that recording.
  for (const who of opt['no-checklist'] ? [] : cfg.identities || []) {
    const context = await newContext(false, false, null);
    const p = await context.newPage();
    await p.goto(who.login.url, { waitUntil: 'networkidle' }).catch(() => {});
    for (const step of who.login.steps || []) {
      if (step.fill) await p.fill(step.fill[0], step.fill[1]);
      if (step.click) await p.click(step.click);
      if (step.storage) await p.evaluate((kv) => { for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, typeof v === 'string' ? v : JSON.stringify(v)); }, step.storage);
      if (step.cookie) await context.addCookies(step.cookie.map((c) => ({ url: who.login.url, ...c })));
    }
    await p.waitForTimeout(who.login.wait || 2500);
    identities[who.name] = await context.storageState();
    await context.close();
  }

  const scope = JSON.stringify([cfg, storageState, process.env.PW_CHANNEL, browser.version(), 1440, 900,
    !!opt.inventory, inventory, !!opt['no-freeze'], !!opt['verify-freeze'], 'self-watch-2', !!opt['parallel-watch'], SELF_WATCH_MS, 'messages-2', 'endless-1', !!opt['request-activity'], virtual ? 'virtual-1' : 'real', 'screen-3']);
  const replayAssets = opt['reuse-assets'] && assets && cacheDir &&
    require('./asset-snapshot').snapshot(cacheDir, scope, new URL(cfg.base).origin);
  if (replayAssets) {
    assets.useSnapshot(replayAssets);
    metrics.assetSnapshot = replayAssets.stats;
  }
  async function renderRoute(route) {
    const url = cfg.base + route;
    const slug = slugOf(route);
    const cache = cacheDir && path.join(cacheDir, createHash('sha256').update(scope).update(route).digest('hex'));
    const recheck = cache && opt['recheck-baseline'] ? cache + '.recheck' : null;
    const dir = path.join(outDir, slug);
    fs.mkdirSync(dir, { recursive: true });
    const skipRoute = () => {
      expired[route] = external[route].map((c) => c.id);
      return null;
    };
    if (!admit(route)) return skipRoute();

    // marked content of this page that changes on its own; filled in once the normal page has been watched
    let volatile = { out: [], look: [], boxes: [], seen: [] };
    let compareWithBase = null; // set once the normal page and the comparison exist
    let compareRuns = null;
    // candidates of this page that have a frozen copy; a later one that shows the same page needs no copy of its own
    const frozenRuns = [];
    // Only replay failures actually seen during boot on this route. Do not use
    // the path-only seed key for external hosts or different query strings.
    const images = new Map(), fallbacks = new Map();
    let overlap = false;
    // Compare freshly captured bytes only. A shared prefix never shares browser or API state.
    const storeImage = lean && paths ? (name, bytes) => {
      const digest = createHash('sha256').update(bytes).digest('hex');
      if (images.has(digest)) {
        metrics.identicalStepShots = (metrics.identicalStepShots || 0) + 1;
        metrics.savedStepBytes = (metrics.savedStepBytes || 0) + bytes.length;
        return { image:images.get(digest), digest };
      }
      fs.writeFileSync(path.join(dir, name), bytes);
      images.set(digest, name);
      return { image:name, digest };
    } : undefined;
    const failedReads = new Set();
    const externalImages = new Map();
    const origin = new URL(url).origin;
    const externalGet = (req) => req.method() === 'GET' && /^https?:/.test(req.url()) &&
      new URL(req.url()).origin !== origin;
    // Chromium can resume intercepted pending requests during context disposal.
    // Disconnect first, after evidence capture. Aborting individual requests can
    // trigger application retries while the page is still running.
    const disposeReplay = async (box, replaying) => {
      if (!box.context) return;
      if (!box.closing) box.closing = (async () => {
        if (replaying) await box.context.setOffline(true);
        await box.context.close();
      })();
      await box.closing;
    };
    // 打开一次页面。seeds 为空时是录制；否则所有接口用 seeds 回放，mutate 指定对哪个接口做什么修改。
    const openOnce = async (seeds, mutate, shot, box) => {
      let failureRun, beforeCommit, commitEvidence, syntheticId;
      const activity = opt['request-activity'] && mutate?.key && mutate.kind === 'body' && !mutate.actions?.length
        ? require('./request-activity').counter() : null;
      const observeCommit = opt['commit-evidence'] && !mutate?.scenario && mutate?.actions?.length >= 2;
      const timing = box.timing;
      const scenario = mutate?.scenario;
      const runtime = mutate?.runtime || (scenario ? replay(scenario, seeds) : null);
      const delayedRead = scenario?.guardRelease && scenario.delayedRead?.startsWith('GET ') ? scenario.delayedRead : null;
      let deferredRead;
      if (mutate && mutate.seeds) seeds = mutate.seeds;
      const context = await newContext(!!runtime, !!seeds, mutate && mutate.identity ? identities[mutate.identity] : undefined);
      // requests sent once the candidate's actions have begun; a change marked "afterActions" applies only from then on
      let acting = false, actionStep = 0, captured = false;
      const targetRequest = mutate?.followup;
      let applied = false;
      const atStep = () => !targetRequest || (!captured && targetRequest.step === actionStep);
      const sentAfter = [];
      const actionRequests = [];
      const actionFailures = [];
      let startupRequestSeen = false;
      // A normal page may depend on a live request missing from the recording.
      // A stable DOM alone does not guarantee repeatable loading behaviour.
      let replayComplete = !!seeds;
      const unrecordedMethods = opt['risk-stop'] && mutate?.actions?.length ? new Set() : undefined;
      const counts = !mutate?.key && opt['request-activity'] && shot === 'baseline' ? new Map() : null;
      // A narrow viewport can still show the startup splash while the recorded
      // desktop page already fetched data. Guard only unmodified viewport probes.
      let awaitingData = !!(opt['light-explore'] && mutate?.viewport && mutate.kind === 'none' &&
        !mutate.key && !mutate.actions?.length && !runtime && stable && base?.counts?.size);
      const mocked = [], failedWrites = [];
      const vt = virtual && seeds ? await virtualClock(context, CLOCK_AT) : null;
      const page = await context.newPage();
      timing?.observe(page, isApi);
      const trackLoading = vt && opt['request-activity'] && mutate?.key &&
        ['body','status'].includes(mutate.kind) && !mutate.actions?.length && !runtime;
      if (trackLoading) {
        vt.loading = require('./request-activity').loadingTracker();
        page.on('requestfinished', req => {
          if (isApi(req) && keyOf(req) === mutate.key) vt.loading.complete();
        });
      }
      if (vt && timing) vt.timing = timing;
      if (runtime) runtime.observe(page, () => vt ? vt.now : Date.now());
      const recording = recheck && !seeds ? require('./baseline-recheck').recording(isApi) : null;
      if (recording) page.on('request', recording.start);
      const seen = [];
      const errors = [];
      Object.assign(box, { context, page, seen, errors });
      // an injected failure may be answered by the project with a delayed retry: see retryWatch
      const watch = adaptive && !runtime && mutate && ['status', 'abort'].includes(mutate.kind) ? retries.open(mutate.key, vt ? () => vt.now : undefined) : null;
      page.on('pageerror', (e) => errors.push(String(e).slice(0, 160)));
      if (seeds) {
        await page.route('**/*', async (r) => {
          const req = r.request();
          if (!mutate?.identity && req.resourceType() === 'image' && externalImages.has(req.url()) && req.method() === 'GET') {
            const headers = await req.allHeaders();
            if (!headers.cookie && !headers.authorization && !headers.range) {
              metrics.replayedImages = (metrics.replayedImages || 0) + 1;
              return r.fulfill(externalImages.get(req.url()));
            }
          }
          if (runtime && assets && assets.cacheable(req)) return assets.serve(r);
          if (runtime && (isApi(req) || !['GET', 'HEAD'].includes(req.method())) && stubs[keyOf(req)] === undefined) {
            let submitted;
            if (req.postData() != null) {
              try { submitted = req.postDataJSON(); } catch { /* Binary or multipart content. */ }
            }
            const reply = runtime.answer(keyOf(req), submitted, Object.fromEntries(new URL(req.url()).searchParams),
              failedReads.has(req.url()));
            runtime.track(req);
            if (scenario?.pathProbe && reply.submitEnvelope) {
              // Use the same synthetic envelope already accepted in the
              // breadth commit probe. Model output never supplies a body.
              reply.body = envelopeOf(seeds);
              runtime.trace().requests.at(-1).synthetic = true;
            }
            if (reply.hold) {
              runtime.hold(reply.hold, () => r.fulfill({ status: reply.status || 200, json: reply.body ?? {} }));
              return;
            }
            if (reply.pending) return;
            if (reply.abort) return r.abort('failed');
            if (reply.delay) await page.waitForTimeout(reply.delay);
            if (reply.seed && delayedRead && !acting && keyOf(req) === delayedRead && !deferredRead) {
              const seed = seeds.get(delayedRead);
              const event = runtime.trace().requests.at(-1);
              deferredRead = async () => {
                event.releasedUnderMask = true;
                await r.fulfill({ status: seed.status, contentType: seed.contentType || 'application/json', body: seed.text });
              };
              return;
            }
            if (reply.seed) {
              const seed = seeds.get(keyOf(req));
              if (!seed) return r.abort('failed');
              return r.fulfill({ status: seed.status, contentType: seed.contentType || 'application/json', body: seed.text });
            }
            return r.fulfill({ status: reply.status || 200, json: reply.body ?? {} });
          }
          if (!isApi(req)) return r.fallback();
          const k = keyOf(req);
          if (!acting) startupRequestSeen = true;
          if (counts) counts.set(k, (counts.get(k) || 0) + 1);
          if (awaitingData && base.counts.has(k)) awaitingData = false;
          if (activity && k === mutate.key) activity.tick();
          // Once a verified repeated-error burst is stopped, keep new requests pending so the
          // page cannot keep hammering the endpoint while the evidence is captured.
          if (vt?.repeatedBurstSnapshot && k === mutate.key) return;
          const seed = seeds.get(k);
          if (!seed && stubs[k] === undefined) replayComplete = false;
          if (!seed && failedReads.has(req.url()) && req.method() === 'GET') return r.abort('failed');
          if (acting) {
            const own = /^(POST|PUT|PATCH|DELETE) /.test(k);
            const entry = actionRequests.find((x) => x.key === k && x.step === actionStep && x.recorded === !!seed && x.write === own);
            if (entry) entry.occurrences += 1;
            else actionRequests.push({ key: k, step: actionStep, recorded: !!seed, write: own, occurrences: 1 });
          }
          if (acting && opt['action-followups']) {
            if (!captured) followups.remember(sentAfter,k,!!seed,actionStep);
          } else if (acting && !sentAfter.some((x) => x.key === k)) sentAfter.push({ key: k, recorded: !!seed });
          // "respond": answers for requests that are not in the recording because only an interaction sends them
          // (saving a form, deleting a row, opening a detail). Without one, such a request goes to the dev server as it is.
          if (!seed) {
            unrecordedMethods?.add(req.method());
            const forced = targetRequest && !targetRequest.recorded && targetRequest.key === k && atStep();
            if (forced) applied = true;
            const hit = forced ? {status:500, body:{}, exact:true} : ((mutate && mutate.respond) || []).find((x) => { const [m, pth] = String(x.endpoint || '').includes(' ') ? x.endpoint.split(' ') : ['', x.endpoint || '']; const clean = pth.replace(/\{[^}]*\}.*$/, '').replace(/\/$/, ''); if (x.exact) return (!m || m.toUpperCase() === req.method()) && new RegExp(`${pth.split(/\{[^}]*\}/).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('[^/]+')}/?$`).test(new URL(req.url()).pathname); return clean && (!m || m.toUpperCase() === req.method()) && new URL(req.url()).pathname.includes(clean); });
            if (beforeCommit && hit?.status === 500 && hit.exact && !['GET','HEAD','OPTIONS'].includes(req.method())
                && !failedWrites.includes(k)) failedWrites.push(k);
            if (hit) return r.fulfill({ status: hit.status || 200, contentType: 'application/json', body: JSON.stringify(hit.body === undefined ? {} : hit.body) });
            // A request that changes something never reaches the backend while states are built: one click path is
            // run many times, and the backend may be a real one. It is answered here with the project's own success
            // envelope, and the candidate says so ("mockedWrites"): what the page shows next rests on a made-up answer.
            if (!['GET', 'HEAD', 'OPTIONS'].includes(req.method())) {
              if (!mocked.includes(k)) mocked.push(k);
              const envelope = envelopeOf(seeds);
              let reply;
              if (beforeCommit?.fields && req.method() === 'POST') {
                try { reply = commitProbe.createReply(envelope, req.postDataJSON()); } catch { /* no JSON payload */ }
                if (reply) syntheticId = true;
              }
              return r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(reply || envelope) });
            }
            return r.fallback();
          }
          if (mutate && mutate.kind === 'all') return r.fulfill({ status: mutate.status, contentType: 'application/json', body: '{}' });
          if (mutate && mutate.key === k && mutate.kind !== 'none' && (!mutate.afterActions || acting) && atStep()) {
            if (targetRequest) applied = true;
            if (watch) { watch.request(); watch.failed(); }
            if (mutate.kind === 'pending') return; // 一直不返回
            if (mutate.kind === 'status') return r.fulfill({ status: mutate.status, contentType: 'application/json', body: JSON.stringify(mutate.body || {}) });
            if (mutate.kind === 'abort') return r.abort('failed');
            if (mutate.kind === 'body') return r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(mutate.body) });
          }
          return r.fulfill({ status: seed.status, contentType: seed.contentType || 'application/json', body: seed.text });
        });
      } else {
        if (lean) page.on('requestfailed', (req) => {
          if (externalGet(req) && isApi(req) && req.failure()?.errorText !== 'net::ERR_ABORTED') failedReads.add(req.url());
        });
        page.on('response', async (resp) => {
          const req = resp.request();
          if (lean && assets && !mutate?.identity && req.resourceType() === 'image' && resp.status() === 200 && externalGet(req)) {
            // The final image can be public while an earlier redirect is
            // account-specific. Replaying by the first URL bypasses every hop.
            try {
              const final = await resp.allHeaders();
              const type = final['content-type'];
              if (!/^image\/(png|jpeg|gif|webp|avif)(;|$)/i.test(type) ||
                  Number(final['content-length']) > 2097152 || externalImages.size >= 64) return;
              let first = req;
              for (;;) {
                if (!externalGet(first)) return;
                const sent = await first.allHeaders();
                const h = first === req ? final : await (await first.response())?.allHeaders();
                if (!h || sent.cookie || sent.authorization || sent.range || h['set-cookie'] ||
                    /private|no-store|no-cache/i.test(h['cache-control']) ||
                    /cookie|authorization|\*/i.test(h.vary)) return;
                const prior = first.redirectedFrom();
                if (!prior) break;
                first = prior;
              }
              const body = await resp.body();
              if (body.length && body.length <= 2097152 && externalImages.size < 64)
                externalImages.set(first.url(), { contentType: type, body });
            } catch { /* An unavailable image remains a normal browser request. */ }
            return;
          }
          if (!isApi(req)) return;
          const text = await resp.text().catch(() => null);
          if (text === null) return;
          let json; try { json = JSON.parse(text); } catch (e) { json = undefined; }
          const entry = { key: keyOf(req), status: resp.status(), contentType: resp.headers()['content-type'], text, json };
          seen.push(entry);
          recording?.response(req, entry);
        });
      }
      const held = mutate?.kind === 'pending' ? mutate.key : null;
      const networkIdle = network(page, (rq) => !(delayedRead && !acting && isApi(rq) && keyOf(rq) === delayedRead) &&
        !(held && (!mutate.afterActions || acting) && atStep() && isApi(rq) && keyOf(rq) === held));
      const idle = activity && opt['light-explore'] && vt
        ? ms => networkIdle(ms) || activity.busy(base?.counts?.get(mutate.key)) : networkIdle;
      if (vt && activity && opt['light-explore']) {
        const active = () => activity.busy(base?.counts?.get(mutate.key));
        const { blankProbe, repeatedProbe } = require('./request-activity');
        const blank = blankProbe(page, active);
        const checkRepeated = opt['stop-repeated-errors'] && stable && base?.checks?.textLen > 0 &&
          !base.checks.ux.some(p => p.check === 'repeated-error-toast') && !runtime;
        const repeated = checkRepeated && repeatedProbe(page, active, () => activity.read(),
          () => page.evaluate(checksInPage, { onlyRepeated: true }).catch(() => null), vt);
        vt.stopOnBlankBurst = async () => {
          if (await blank()) return true;
          if (repeated && await repeated()) {
            vt.repeatedErrorBurst = true;
            return true;
          }
          return false;
        };
      }
      if (adaptive) await observe(page);
      if (mutate && mutate.viewport) await page.setViewportSize(mutate.viewport);
      timing?.phase('navigation');
      await page.goto((mutate && mutate.url) || url, { waitUntil: 'domcontentloaded', timeout: 45000 }).catch(() => {});
      // wait for the page, then for the retries of an injected failure to stop
      if (opt['light-explore'] && seeds && mutate?.kind === 'body' && !runtime && !mutate.actions?.length) {
        box.stopChecking = require('./responsiveness').monitor(page, box.unresponsive);
      }
      timing?.phase('initialReady');
      const settle = async (o) => {
        const prev = o.action && timing?.phase('actionSettle');
        if (vt) await (o.adaptive ? settleVirtual(page, idle, cfg, vt, o) : advance(page, idle, vt, o.action ? 600 : cfg.settle || 1200, 0, runtime && o.action ? 200 : 100));
        else await settlePage(page, idle, cfg, o);
        if (prev) timing.phase(prev);
        if (!watch) return;
        if (vt) {
          const stop = vt.now + 20000;
          for (let left = watch.remaining(cfg.settle || 1200); left && vt.now < stop; left = watch.remaining(cfg.settle || 1200)) await advance(page, idle, vt, Math.min(left, 100));
          return;
        }
        const end = Date.now() + 20000;
        for (let left = watch.remaining(cfg.settle || 1200); left && Date.now() < end; left = watch.remaining(cfg.settle || 1200)) await page.waitForTimeout(Math.min(left, 100));
      };
      await settle({ adaptive, held, boot: !!(lean && runtime),
        // A background image can become visible before the delayed error
        // message. Keep the original time limit and normal blank-burst exit.
        requireText: !!(opt['light-explore'] && mutate?.kind === 'body' && !mutate.actions?.length &&
          !runtime && stable && base?.fp?.textLen && !mutate.watchSelf),
        awaitingData: awaitingData ? () => awaitingData : null });
      // "timeout": the same request that never returns, seen after the time limit the page gave it has passed
      let timedOut = null;
      const observeTimeout = async () => {
        const limits = await page.evaluate(() => window.__uxLimits || []).catch(() => []);
        const mine = limits.filter((x) => x.key === held && !x.fired).map((x) => x.ms);
        if (mine.length && Math.max(...mine) <= 300000) {
          await advance(page, idle, vt, Math.max(...mine) + 500, 15000, 500);
          await settle({ adaptive, held });
          timedOut = Math.max(...mine);
        }
      };
      if (vt && mutate?.afterLimit && !mutate.pendingShot) await observeTimeout();
      // 候选要求的页面操作（点击、输入），做完再等一小段时间
      const actionErrors = [];
      const skippedActions = [];
      const expectedPage = runtime && pageKey(url);
      let finalStep;
      // With a paused clock, waiting on the first input cannot finish a delayed
      // mount. Advance only before any user action or timed experiment starts.
      const firstInput = scenario?.fixture?.queryOnly && mutate.actions[1]?.fill?.[0];
      if (vt && firstInput && pageKey(page.url()) === expectedPage) {
        const field = page.locator(firstInput).first();
        for (let tries = 0; tries < 4; tries++) {
          if (await field.isVisible().catch(() => false) &&
              await field.isEditable({ timeout: 250 }).catch(() => false)) break;
          await advance(page, idle, vt, 400, 500, 200);
        }
      }
      // Playwright's locator wait cannot run a paused page timer. An idle splash
      // can precede even the first API call. Advance before any interaction, and
      // never replay an action or move the clock inside a timed scenario.
      let firstControlWaitMs = 0;
      // A transition replay begins with a checkpoint boundary, then a click.
      const first = mutate?.actions?.[scenario?.transition ? 1 : 0];
      const selector = first?.click || first?.hover || first?.fill?.[0];
      const quietStart = vt && selector && opt['light-explore'] && !startupRequestSeen && !runtime &&
          mutate.kind === 'none' && !mutate.key && !mutate.expect && !first.optional && !first.or &&
          !mutate.actions.some(a => a.wait != null);
      if (vt && selector && (scenario?.transition || quietStart) && pageKey(page.url()) === pageKey(url)) {
        const control = page.locator(scenario?.transition ? selector + ' >> visible=true' : selector).first();
        while (firstControlWaitMs < 1200 && pageKey(page.url()) === pageKey(url)) {
          if (await control.isVisible().catch(() => true)) break;
          timing?.phase('firstControlWait');
          await advance(page, idle, vt, 200, 200, 200);
          firstControlWaitMs += 200;
        }
      }
      acting = true;
      for (let act of (mutate && mutate.actions) || []) {
        actionStep++;
        if (runtime && pageKey(page.url()) !== expectedPage) {
          const left = url;
          if (scenario?.transition) {
            const error = Error('functional scenario left its starting page');
            const failure = await runtime.classifyActionFailure(page, act, error, left);
            actionErrors.push(`${JSON.stringify(act)}: [${failure.code}] ${failure.detail}`);
          } else {
            actionErrors.push('functional scenario left its starting page');
          }
          break;
        }
        try {
          if (timing) {
            const name = ['begin', 'checkpoint', 'editSubmit', 'rowEntry', 'fill', 'click', 'wait', 'release',
              'resumeSearch', 'hover', 'upload'].find(k => act[k] !== undefined);
            timing.action(name ?? 'otherAction');
          }
          if (runtime && act.begin !== undefined) {
            await runtime.begin(page, act.begin);
            if (act.begin === (scenario.transition ? 2 : 1) && delayedRead) {
              // Never release before the initial write is pending and a real mask covers the button.
              const target = scenario.guardRelease;
              if (!deferredRead || await runtime.pendingSubmitGuard(page, target) !== 'loading-mask')
                throw Error('background read or loading mask missing');
              await deferredRead();
              await settle({ adaptive: false, action: true, held });
              if (pageKey(page.url()) !== expectedPage) throw Error('functional scenario left its starting page');
            }
            continue;
          }
          if (runtime && act.checkpoint !== undefined) {
            timing?.phase('uxObservation');
            if (scenario.transition && (scenario.steps[act.checkpoint].outcome === 'failure' || scenario.steps[act.checkpoint].fail)) {
              await runtime.settleTransitionFailure(act.checkpoint, ms =>
                vt ? advance(page, idle, vt, ms, 200, 400) : page.waitForTimeout(ms));
              if (pageKey(page.url()) !== expectedPage) throw Error('functional scenario left its starting page');
            }
            if (scenario.steps[act.checkpoint].checks.some((c) => c.staleWithoutFeedback)) {
              await runtime.waitForFailure(page, (ms) => vt ? advance(page, idle, vt, ms, 1500, 500) : page.waitForTimeout(ms));
              if (pageKey(page.url()) !== expectedPage) throw Error('functional scenario left its starting page');
            }
            await runtime.confirmUX(page, act.checkpoint, (ms) =>
              vt ? advance(page, idle, vt, ms, 1000, 250) : page.waitForTimeout(ms));
            if (pageKey(page.url()) !== expectedPage) throw Error('functional scenario left its starting page');
            timing?.phase('fingerprint');
            const point = await page.evaluate(fingerprintInPage, { out: volatile.out, look: volatile.look });
            const png = await runtime.checkpoint(page, act.checkpoint, dir, shot, {
              hash: hash(point.tree + point.fullText), treeHash: hash(point.tree), units: unitsOf(point),
            }, storeImage, timing);
            if (mutate.captureFailure && act.checkpoint === 1 && !vt?.thrown.length &&
                !actionErrors.length && !skippedActions.length) {
              const trace = prefix.snapshot(runtime.trace(), errors);
              if (trace) {
                const fp = await page.evaluate(fingerprintInPage, { out: volatile.out, look: volatile.look }).catch(() => null);
                if (fp && fp.tree === point.tree && fp.fullText === point.fullText) {
                  const checks = await page.evaluate(checksInPage).catch(() => null);
                  if (checks) failureRun = { fp, png, checks, trace, finalUrl: page.url(), errors: [...errors], mocked: [...mocked],
                    actionErrors: [], skippedActions: [], sentAfter: [...sentAfter], frozen: null };
                }
              }
            }
            if (vt && act === mutate.actions.at(-1)) finalStep = { point, png };
            continue;
          }
          if (runtime && act.resumeSearch) {
            if (!await runtime.resumeSearch(page, () => settle({ adaptive: false, action: true, held }))) continue;
            act = act.resumeSearch;
          }
          if (runtime && act.release) await runtime.release(act.release);
          if (scenario?.pathProbe && act.markDraft) await runtime.prepareProbe(page, act);
          if (runtime && act.rowEntry) await runtime.rowEntry(page, act.rowEntry);
          else if (runtime && act.editSubmit) await runtime.editSubmit(page, act.editSubmit, () => settle({ adaptive: false, action: true, held }));
          else if (scenario?.transition && act.click) {
            if (act.query || act.draft !== undefined) await runtime.prepareProbe(page, act);
            // A disabled or covered target must not fall back to a different
            // button with the same text, particularly on the second click.
            if (act.follow && await runtime.guardedTransition(page, act, () =>
                settle({ adaptive: false, action: true, held }))) continue;
            if (pageKey(page.url()) !== expectedPage) throw Error('functional scenario left its starting page');
            const scope = act.within ? page.locator(String(act.within) + ' >> visible=true') : page;
            if (act.within && await scope.count() !== 1) throw Error(`click scope matched ${await scope.count()} visible elements`);
            const target = scope.locator(act.click + ' >> visible=true');
            const count = await target.count();
            if (count !== 1 && !(act.repeatedBlock && !act.within && count > 1))
              throw Error(`click selector matched ${count} visible elements: ${act.click}`);
            const chosen = count > 1 ? target.first() : target;
            await chosen.click({ timeout: 1500 });
          }
          else if (act.click) {
            if (runtime && await runtime.retryBlocked(page, act, () => settle({ adaptive: false, action: true, held }))) {
              skippedActions.push({ action: JSON.stringify(act).slice(0, 160), reason: 'retry blocked' });
              continue;
            }
            if (runtime && act.optional) {
              const guard = await runtime.pendingSubmitGuard(page, act);
              if (guard) {
                // A transient mask is not a defence. Try the real click if it clears.
                await settle({ adaptive: false, action: true, held });
                if (await runtime.pendingSubmitGuard(page, act) === guard) {
                  metrics.guardedSubmits++;
                  runtime.noteSubmitGuard(guard);
                  skippedActions.push({ action: JSON.stringify(act).slice(0, 160), reason: guard });
                  continue;
                }
              }
            }
            if (runtime && scenario.fixture?.queryOnly) await runtime.beforeSearch(page, act, () =>
              settle({ adaptive: false, action: true, held }));
            // "or": a second selector, tried when the first one finds nothing to click (the mark of a button may be lost inside a component)
            if (observeCommit && act === mutate.actions.at(-1)) {
              const form = await page.evaluate(commitProbe.inspect).catch(() => null);
              if (form?.fields) beforeCommit = { ...form, writes: mocked.length };
            }
            const clickUnique = async (raw, within) => {
              const clean = raw.replace(/\s*>>\s*nth=0\s*$/, '');
              let root = null;
              if (within) {
                root = page.locator(`${within} >> visible=true`);
                const roots = await root.count();
                if (roots !== 1) throw new Error(`click scope matched ${roots} visible elements: ${within}`);
              }
              const loc = root ? root.locator(`${clean} >> visible=true`) : page.locator(`${clean} >> visible=true`);
              const count = await loc.count();
              if (count !== 1 && !(act.repeatedBlock && !within && count > 1))
                throw new Error(`click selector matched ${count} visible elements: ${clean}`);
              const chosen = count > 1 ? loc.first() : loc;
              if (await chosen.isDisabled().catch(() => false)) throw new Error(`click target is disabled: ${clean}`);
              await chosen.click({ timeout: 2500 });
            };
            const tryClick = async (sel) => {
              // Element 系列组件会在两个汉字的按钮文字中间自动加空格（“编辑”显示成“编 辑”），按文字找不到时换成带空格的再试一次
              const spaced = sel.replace(/(^text=|['"])([\u4e00-\u9fa5])([\u4e00-\u9fa5])(?=['"]|$)/g, '$1$2 $3');
              try { await clickUnique(sel, act.within); } catch (e) {
                if (spaced === sel || !/matched 0 visible/.test(String(e))) throw e;
                await clickUnique(spaced, act.within);
              }
            };
            const hint = paths && runtime && act.or && act.click.startsWith('[data-uxb') && fallbacks.get(act.click);
            if (hint && hint === act.or && !await page.locator(act.click.split(':not(')[0]).count()
                && await page.locator(hint).count() === 1 && await page.locator(hint).isVisible()) {
              await tryClick(hint);
              metrics.reusedSelectors = (metrics.reusedSelectors || 0) + 1;
            } else {
              try {
                await tryClick(act.click);
              } catch (e) {
                const missing = /matched 0 visible/.test(String(e));
                if (!act.or || !missing) throw e;
                await tryClick(act.or);
                if (runtime && paths) fallbacks.set(act.click, act.or);
              }
            }
          }
          else if (act.fill) {
            const root = act.within ? page.locator(String(act.within) + ' >> visible=true') : null;
            if (root && await root.count() !== 1) throw new Error(`fill scope matched ${await root.count()} visible elements: ${act.within}`);
            const loc = root ? root.locator(act.fill[0] + ' >> visible=true') : page.locator(act.fill[0] + ' >> visible=true');
            if (await loc.count() !== 1) throw new Error(`fill selector matched ${await loc.count()} visible elements: ${act.fill[0]}`);
            await loc.fill(String(act.fill[1]), { timeout: 3000 });
          }
          else if (act.hover) {
            const root = act.within ? page.locator(String(act.within) + ' >> visible=true') : null;
            if (root && await root.count() !== 1) throw new Error(`hover scope matched ${await root.count()} visible elements: ${act.within}`);
            const loc = root ? root.locator(act.hover + ' >> visible=true') : page.locator(act.hover + ' >> visible=true');
            if (await loc.count() !== 1) throw new Error(`hover selector matched ${await loc.count()} visible elements: ${act.hover}`);
            await loc.hover({ timeout: 3000 });
          }
          // choose a file in a file input (the input may be hidden): {"upload": ["input[type=file]", {"name": "users.xlsx", "text": "..."}]}
          else if (act.upload) {
            const root = act.within ? page.locator(String(act.within)) : null;
            if (root && await root.count() !== 1) throw new Error(`upload scope matched ${await root.count()} elements: ${act.within}`);
            const loc = root ? root.locator(act.upload[0]) : page.locator(act.upload[0]);
            if (await loc.count() !== 1) throw new Error(`upload selector matched ${await loc.count()} elements: ${act.upload[0]}`);
            await loc.setInputFiles({ name: (act.upload[1] || {}).name || 'file.txt', mimeType: (act.upload[1] || {}).mimeType || 'application/octet-stream', buffer: Buffer.from(String((act.upload[1] || {}).text || 'x')) }, { timeout: 3000 });
          }
          if (act.wait || (adaptive && act.wait === 0)) await (vt ? advance(page, idle, vt, act.wait, runtime ? 0 : undefined,
            lean && runtime ? 200 : 100) : page.waitForTimeout(act.wait));
          // A functional scenario may deliberately hold a request over several
          // steps. Keep its original action timing instead of waiting for idle.
          else await settle({ adaptive: adaptive && !runtime, action: true, held });
        } catch (e) {
          let failure = null;
          if (runtime && scenario?.transition && expectedPage && pageKey(page.url()) !== expectedPage) {
            const left = url;
            failure = await runtime.classifyActionFailure(page, act, e, left);
          } else if (runtime && scenario?.transition && act.click) {
            const left = expectedPage && pageKey(page.url()) !== expectedPage ? url : null;
            failure = await runtime.classifyActionFailure(page, act, e, left);
          } else if (!runtime && (act.click || act.fill || act.hover || act.upload)) {
            const text = String(e);
            const kind = /disabled/i.test(text) ? 'stable-disabled'
              : /loading-mask|aria-busy|spinner/i.test(text) ? 'loading-mask'
              : /dialog|modal|drawer|overlay/i.test(text) && /intercepts pointer|not visible/i.test(text) ? 'dialog-occluded'
              : /Timeout/i.test(text) ? 'click-timeout'
              : /matched 0|scope matched 0|not visible|hidden/i.test(text) ? 'selector-missing'
              : /matched [2-9]|matched \d{2,}/i.test(text) ? 'ambiguous-selector'
              : 'action-failed';
            failure = { kind, code: kind, category: 'action-failure', detail: text.split('\n')[0].slice(0, 160), step: actionStep, action: JSON.stringify(act).slice(0, 160) };
            actionFailures.push(failure);
          }
          // "optional": the control may rightly be absent or disabled (a save button while its request runs); the checks decide
          // ... but why it was not done is kept: a control that is absent or disabled is an answer, a selector that
          // matches nothing sensible or a page that no longer answers is not
          if (act.optional) {
            const sel = act.click || (act.fill && act.fill[0]) || act.hover || (act.upload && act.upload[0]) || null;
            let reason = 'unknown';
            try {
              const loc = sel ? page.locator(sel) : null;
              const n = loc ? await loc.count() : 0;
              reason = !loc ? 'no selector' : n === 0 ? 'absent' : await loc.first().isDisabled().catch(() => false) ? 'disabled' : !(await loc.first().isVisible().catch(() => false)) ? 'hidden' : 'present but the action failed';
            } catch (e2) { reason = /selector|parsing/i.test(String(e2)) ? 'selector not valid' : 'page does not answer'; }
            skippedActions.push({ action: JSON.stringify(act).slice(0, 160), reason, error: String(e).split('\n')[0].slice(0, 100) });
            if (['selector not valid', 'page does not answer'].includes(reason) ||
                (runtime && !['absent', 'hidden', 'disabled'].includes(reason))) {
              actionErrors.push(`${JSON.stringify(act)}: optional action not done (${reason})`);
            }
            continue;
          }
          const why = failure ? `[${failure.code}] ${failure.detail}` : String(e).split('\n')[0].slice(0, 100);
          actionErrors.push(`${JSON.stringify(act)}: ${why}`); if (runtime) break;
        }
      }
      // 候选自带的到达断言（可选），沿用第一版的四种写法；这里只认用户看得见的文字和元素
      // The page can finish an upload or a deferred handler after the DOM
      // appears quiet. Wait for a missing explicit message without clicking again.
      let messageWaitMs = 0;
      if (vt && mutate?.messageTarget && !actionErrors.length && !skippedActions.length) {
        const ids = new Set(String(mutate.messageTarget).split(/\s+/));
        const targets = messageUnits.filter(m => ids.has(m.id));
        while (targets.length && messageWaitMs < 1200 && pageKey(page.url()) === pageKey(url)) {
          const history = await page.evaluate(() => window.__uxMsgs || []).catch(() => null);
          if (!history || history.length) break;
          timing?.phase('targetFeedback');
          await advance(page,idle,vt,200,200,200);
          messageWaitMs += 200;
        }
      }
      if (beforeCommit && !actionErrors.length && !skippedActions.length) {
        const after = await page.evaluate(commitProbe.inspect).catch(() => null);
        if (after) {
          const { fields, empty, placeholder, successes, rows, unnamed, writes } = beforeCommit;
          commitEvidence = { fields, empty, placeholder, closed: !after.dialog,
            success: after.successes > successes, moreRows: after.rows > rows, moreUnnamed: after.unnamed > unnamed,
            mockedWrites: mocked.slice(writes), failedWrites, syntheticId: !!syntheticId };
        }
      }
      timing?.phase('finalChecks');
      let expectResult = null;
      if (mutate && mutate.expect) {
        expectResult = await page.evaluate((ex) => {
          const text = document.body.innerText.replace(/\s+/g, ' ');
          const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && (el.checkVisibility ? el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) : true); };
          const out = [];
          if (ex.textContains !== undefined) out.push({ check: `textContains=${ex.textContains}`, ok: text.includes(ex.textContains) });
          if (ex.textMissing !== undefined) out.push({ check: `textMissing=${ex.textMissing}`, ok: !text.includes(ex.textMissing) });
          if (ex.selectorExists !== undefined) { let els = []; try { els = [...document.querySelectorAll(ex.selectorExists)]; } catch (e) { /* 选择器写错按不成立算 */ } out.push({ check: `selectorExists=${ex.selectorExists}`, ok: els.some(shown) }); }
          if (ex.selectorText) { let els = []; try { els = [...document.querySelectorAll(ex.selectorText.selector)]; } catch (e) { /* 同上 */ } out.push({ check: `selectorText=${ex.selectorText.selector} ~ ${ex.selectorText.contains}`, ok: els.some((el) => shown(el) && el.innerText.includes(ex.selectorText.contains)) }); }
          return { ok: out.length > 0 && out.every((x) => x.ok), checks: out };
        }, mutate.expect).catch((e) => ({ ok: false, checks: [{ check: 'error', ok: false, detail: String(e).slice(0, 100) }] }));
      }
      const capture = async (shot, early = false) => {
        // Network traffic while creating the screenshot and self-contained
        // snapshot cannot be evidence for a prior user action.
        captured = true;
        timing?.phase('fingerprint');
        const fp = await page.evaluate(fingerprintInPage, { out: volatile.out, look: volatile.look }).catch((e) => ({ tree: `ERROR ${e}`, lines: [], toasts: [], textLen: 0, text: '' }));
        // 程序检查：能直接量出来的问题（露出 undefined、文字被截断或撑出、整页横向滚动）
        timing?.phase('finalChecks');
        const checks = await page.evaluate(checksInPage).catch(() => null);
        // 整页截图，冻结动画、隐藏输入光标
        const sameStep = finalStep && !actionErrors.length && finalStep.point.tree === fp.tree &&
          finalStep.point.fullText === fp.fullText && !mutate.expect;
        if (sameStep) metrics.reusedStepShots++;
        timing?.phase('finalImage');
        const png = sameStep ? finalStep.png : await page.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide' }).catch(() => null);
        if (shot && png) fs.writeFileSync(path.join(dir, `${shot}.png`), png);
        // serialize() fetches assets itself. Those requests are not part of the user journey.
        timing?.phase('compare');
        const trace = runtime && structuredClone(runtime.trace());
        // 把这个状态冻结成自包含的静态 HTML（沿用第一版的做法），供之后离线做静态检查、作为可复查的产物
        let frozen = null;
        // A candidate that shows the normal page again is dropped when the states are merged, and its frozen copy with it:
        // compare first and do not freeze it at all. The result of the comparison is kept for the merge.
        let sameAsBase = null;
        if (fast && shot && shot !== 'baseline' && png && compareWithBase) sameAsBase = await compareWithBase({ fp, png }).catch(() => null);
        let twin = null;
        if (fast && shot && shot !== 'baseline' && png && compareRuns && !(sameAsBase && sameAsBase.same)) {
          // A screening group may still be discarded while the first independent
          // fields run. Never let another candidate depend on its temporary HTML.
          for (const other of frozenRuns) if (!(overlap && other.shot.startsWith('g')) && (await compareRuns(other, { fp, png }).catch(() => null))?.same) { twin = other.shot; break; }
        }
        const stepsPassed = lean && trace && !actionErrors.length && !errors.length &&
          !trace.unused.length && !trace.blocked.length && trace.checkpoints.length === scenario.steps.length &&
          trace.checkpoints.every((p) => p.checks.every((c) => c.ok));
        // Step-evidence candidates already have per-step screenshots and a
        // request trace. A static HTML copy is optional there, and freezing a
        // failed page can wait on asset fetches with the virtual clock paused.
        const skipLeanSnapshot = lean && shot && shot !== 'baseline';
        const snapshotEligible = shot && png && !opt['no-freeze'] && !(sameAsBase && sameAsBase.same) && !twin;
        if (stepsPassed && !sameAsBase?.same && !twin) metrics.omittedSnapshots++;
        else if (!stepsPassed && skipLeanSnapshot && snapshotEligible) metrics.omittedSnapshots++;
        timing?.phase('freeze');
        if (!stepsPassed && !skipLeanSnapshot && snapshotEligible) {
          try {
            // 不走 normalize-snapshot：它把“div 里直接放 li”改写成 div>ul 时会丢掉外层 div 的属性，侧边栏之类的布局会错位
            const html = inlineHtml(await serialize(page, { timeoutMs: freezeTimeoutMs }));
            fs.writeFileSync(path.join(dir, `${shot}.html`), html);
            frozen = { bytes: html.length, issues: snapshotIssues(html).slice(0, 8) };
            // 可选的自检：重新打开冻结的文件截图，和活页面的截图比相似度
            if (opt['verify-freeze']) {
              const vp = await context.newPage();
              await vp.setContent(html, { waitUntil: 'load' }).catch(() => {});
              const again = await vp.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide' }).catch(() => null);
              await vp.close();
              if (again) {
                const sp = await context.newPage();
                const [a, b] = [await sp.evaluate(signatureInPage, [png.toString('base64'), CELL]), await sp.evaluate(signatureInPage, [again.toString('base64'), CELL])];
                await sp.close();
                const sim = similarity(a, b);
                frozen.similarity = { plain: Number(sim.plain.toFixed(4)), content: Number(sim.content.toFixed(4)) };
              }
            }
          } catch (e) { frozen = { error: String(e).split('\n')[0].slice(0, 120) }; }
          if (fast && shot !== 'baseline' && frozen && !frozen.error) frozenRuns.push({ shot, fp, png, frozen });
        }
        timing?.phase('watch');
        let selfChanging = null;
        if (mutate && mutate.watchSelf) {
          let watching = await page.evaluate(selfChangingInPage, true).then(() => true, () => false);
          const clock = vt ? () => vt.now : Date.now;
          for (const end = clock() + mutate.watchSelf; watching && clock() < end;) {
            await (vt ? advance(page, idle, vt, 500) : page.waitForTimeout(500));
            selfChanging = await page.evaluate(selfChangingInPage, false).catch(() => null);
            watching = !!selfChanging;
          }
        }
        if (vt) for (const m of vt.thrown) { const text = m.slice(0, 160); if (!errors.includes(text)) errors.push(text); }
        timing?.phase('close');
        const finalUrl = page.url();
        if (!early) await disposeReplay(box, !!seeds);
        const loadingMs = vt?.loading && checks?.busy && !base?.checks?.busy && networkIdle(20) ?
          vt.loading.duration() : 0;
        const requestActivity = activity && { ...(vt?.repeatedBurstSnapshot || activity.read()), endedOnBurst: !!vt?.endedOnBurst, ...(vt?.repeatedErrorBurst ? {burstReason: "repeated-error-toast"} : {}), baselineCount: base?.counts?.get(mutate.key) ?? null };
        const recorded = recording?.fingerprint({ fp, png, errors, finalUrl });
        if (targetRequest && !applied) actionErrors.push('target request absent at action ' + targetRequest.step);
        const runtimeFailures = trace?.actionFailures || [];
        return { followup: targetRequest && { ...targetRequest, applied }, recorded, replayComplete, counts, loadingMs, firstControlWaitMs, messageWaitMs, unrecordedMethods, requestActivity: requestActivity || undefined, failureRun, commitEvidence, sentAfter, actionRequests, actionFailures: [...actionFailures, ...runtimeFailures], mocked, skippedActions, fp, png, seen, errors: early ? errors.slice() : errors, finalUrl, actionErrors, expectResult, frozen, checks, trace, selfChanging, sameAsBase, twin, timedOut };
      };
      if (!mutate?.pendingShot) return capture(shot);
      // One held request at two points in page time. Snapshot the first frame
      // before advancing, so errors and toast history cannot leak backwards.
      box.pendingRun = await capture(mutate.pendingShot, true);
      timing?.phase('timeoutAdvance');
      await observeTimeout();
      const late = await capture(shot);
      return { ...late, pendingRun: box.pendingRun };
    };

    // A changed response can leave the page in an endless loop (for example endless redirects when the route list is broken).
    // Such a page never answers evaluate() or screenshot(), so every open has a hard time limit; the state is kept as "unresponsive".
    const open = (seeds, mutate, shot, queuedAt = profile && performance.now()) => scheduler.run(async () => {
      if (!admit(route, mutate?.scenario?.budgetGroup)) return { budgetSkipped: true };
      const type = !seeds ? 'record' : mutate?.scenario ? 'scenario' : (!shot || shot === 'baseline') ? 'prepare' : 'candidate';
      const box = { timing: profile?.begin(route, shot, type, queuedAt) };
      let timer;
      const limit = new Promise((res) => {
        timer = setTimeout(() => res('hung'), HANG_MS);
        box.unresponsive = () => { box.stalled = true; res('hung'); };
      });
      let r;
      try { r = await Promise.race([openOnce(seeds, mutate, shot, box), limit]); }
      catch (e) {
        await disposeReplay(box, !!seeds).catch(() => {});
        throw e;
      } finally { clearTimeout(timer); box.stopChecking?.(); }
      if (r !== 'hung') {
        box.timing?.finish(false);
        return r;
      }
      let finalUrl = null; try { finalUrl = box.page.url(); } catch (e) { /* page is gone */ }
      await Promise.race([disposeReplay(box, !!seeds).catch(() => {}), new Promise((res) => setTimeout(res, 5000))]);
      if (shot) { fs.rmSync(path.join(dir, `${shot}.png`), { force: true }); fs.rmSync(path.join(dir, `${shot}.html`), { force: true }); }
      console.log(`${route}  page stopped responding${mutate && mutate.key ? ` (${mutate.kind} ${mutate.key})` : ''}`);
      box.timing?.finish(true);
      return { pendingRun: box.pendingRun, hung: true, stalled: !!box.stalled, fp: { tree: 'UNRESPONSIVE', lines: [], toasts: [], units: [], textLen: 0, text: '' }, png: null, seen: box.seen || [], errors: box.errors || [], finalUrl, actionErrors: [], expectResult: null, frozen: null, checks: null };
    }, !!(lean && !opt['depth-seconds'] && !mutate));

    let seeds, base, noise, stable, baselineTries;
    const transitionTasks = new Map();
    const singleRoute = scenario => scenario.steps.every(s => s.route === undefined || s.route === route);
    const scenarioInput = c => ({ key: null, kind: 'none', actions: c.actions || [], scenario: c.scenario });
    const htmlPath = path.join(dir, 'baseline.html');
    let cached = cache && fs.existsSync(cache) ? v8.deserialize(fs.readFileSync(cache)) : null;
    // The normal rendering cache has no record of failed external GETs.
    // A partial replay cannot distinguish those from newly requested URLs.
    // Record again for step evidence, keeping exact URLs in this run only.
    if (lean && cached && !cached.base?.replayComplete) cached = null;
    const seedsFrom = recording => {
      const fresh = new Map();
      for (const s of recording.seen) if (!fresh.has(s.key) && stubs[s.key] === undefined) fresh.set(s.key, s);
      return fresh;
    };
    let rec;
    if (!cached && recheck && fs.existsSync(recheck)) {
      // Never skip a live recording after an HTTP error. Only the extra
      // stability probes and the baseline rendering can be reused.
      rec = await open(null, null, null);
      if (rec.budgetSkipped) return skipRoute();
      if (rec.recorded && !failedReads.size && !externalImages.size) {
        const pending = v8.deserialize(fs.readFileSync(recheck));
        if (pending.recorded === rec.recorded && (!lean || pending.base?.replayComplete)) {
          cached = { ...pending, seeds: seedsFrom(rec) };
          (metrics.revalidated ??= []).push(route);
        }
      }
    }
    if (cached) {
      ({ seeds, base, noise, stable, baselineTries } = cached);
      if (cached.volatile) volatile = cached.volatile;
      fs.writeFileSync(path.join(dir, 'baseline.png'), base.png);
      if (cached.html) fs.writeFileSync(htmlPath, cached.html);
      metrics.reused.push(route);
    } else {
      rec ??= await open(null, null, null);
      if (rec.budgetSkipped) return skipRoute();
      seeds = seedsFrom(rec);
      baselineTries = 0;
      // Watch the normal page for a few seconds with nothing sent to it. What changes then changes on its own and
      // must not make two states look different. A page that could not be watched is recorded as such, not as "nothing changes".
      let observedPair = null;
      if (fast && inventory.length) {
        // The watcher captures an unmodified frame before it advances time.
        // Only use this frame with a second, independent baseline on static pages.
        const parallel = opt['parallel-watch'] && jobs >= 2 && pages.length === 1 && virtual &&
          !opt['depth-seconds'] && !external && opt['no-checklist'];
        const [watched, normal] = await Promise.all([
          open(seeds, { kind: 'none', watchSelf: SELF_WATCH_MS }, null),
          parallel ? open(seeds, null, 'baseline') : null
        ]);
        if (normal?.budgetSkipped) return skipRoute();
        if (watched.budgetSkipped) return skipRoute();
        const found = watched.selfChanging;
        if (normal && found?.length === 0 && [watched, normal].every(r =>
            r.replayComplete && r.png && r.checks && !r.hung && !r.errors.length && !r.actionErrors.length) &&
            normal.finalUrl === watched.finalUrl && normal.fp.tree === watched.fp.tree &&
            normal.fp.fullText === watched.fp.fullText && normal.png.equals(watched.png)) {
          observedPair = [normal, watched];
          (metrics.watchedBaselines ??= []).push(route);
        }
        const unitsOf$ = (kind) => [...new Set((found || []).filter((x) => x.small && x.changes === kind).flatMap((x) => x.units))];
        volatile = found ? { out: unitsOf$('content'), look: unitsOf$('look'), boxes: found.filter((x) => x.small).map((x) => x.box),
          seen: found.map((x) => ({ units: x.units, changes: x.changes, before: x.before, after: x.after, leftOut: x.small })) } : { out: [], look: [], boxes: [], seen: null };
        if (volatile.seen === null || volatile.seen.length) console.log(`${route}  content that changes on its own: ${volatile.seen === null ? 'the page could not be watched' : volatile.seen.map((x) => `${x.units.join(' ')} (${x.changes}${x.leftOut ? '' : ', too large to leave out'})`).join(', ')}`);
      }
      // 正常情况打开两次：结构和文字应当相同；截图里自己会变的区域记下来，之后不参与比较。
      // 两次差得太多说明其中一次没渲染完（机器忙时会发生），这时重来，最多三轮。
      let again;
      do {
        baselineTries += 1;
        if (baselineTries === 1 && observedPair) {
          [base, again] = observedPair;
        } else if (baselineTries === 1 && functionalOnly && !inventory.length && !rec.hung) {
          // Only an identical recording can replace the second baseline. Never
          // infer a pixel noise mask from a live/mock difference.
          const preparing = open(seeds, null, 'baseline');
          // The live recording is complete. These isolated replays need only
          // its seeds. Keep the same scheduler, stability gate and shot order.
          // No fixture, pruning or per-route budget may change the indices.
          if (lean && opt['overlap-transitions'] && opt['no-freeze'] && jobs > 1 &&
              active.length === 1 && !paths && !opt['depth-seconds'] &&
              external[route].every(c => c.source === 'transition' && c.scenario.transition &&
                !c.scenario.fixture && singleRoute(c.scenario))) {
            external[route].forEach((c, i) => {
              const shot = 'c' + String(i + 1).padStart(2, '0');
              transitionTasks.set(i, open(seeds, scenarioInput(c), shot)
                .then(run => ({run}), error => ({error})));
            });
            metrics.overlappedTransitions = transitionTasks.size;
          }
          base = await preparing;
          if (base.budgetSkipped) return skipRoute();
          if (rec.png && base.png?.equals(rec.png) && base.fp.tree === rec.fp.tree && base.fp.fullText === rec.fp.fullText) {
            again = rec;
            metrics.matchedRecordings.push(route);
          } else again = await open(seeds, null, null);
        } else {
          [base, again] = baselineTries === 1 ? await Promise.all([open(seeds, null, 'baseline'), open(seeds, null, null)])
            : [await open(seeds, null, 'baseline'), await open(seeds, null, null)];
        }
        if (base.budgetSkipped || again.budgetSkipped) return skipRoute();
        noise = await pixelDiff(helper, base.png, again.png, []);
        stable = base.fp.tree === again.fp.tree && base.fp.fullText === again.fp.fullText && !noise.sizeDiffers;
      } while ((!stable || noise.ratio > 0.02) && baselineTries < 3);
      base.replayComplete = !!(base.replayComplete && again.replayComplete);
      const failed = [...seeds.values()].some(s => s.status >= 400);
      const destination = failed ? (rec.recorded && recheck) : cache;
      if (destination && !rec.hung && !failedReads.size && !externalImages.size && stable && noise.ratio <= 0.02 && base.png && again.png && base.checks &&
          (base.frozen || opt['no-freeze'])) {
        const html = base.frozen ? fs.readFileSync(htmlPath) : null;
        const source = failed ? { recorded: rec.recorded } : { seeds };
        fs.writeFileSync(destination, v8.serialize({ ...source, base, noise, stable, baselineTries, html, volatile }), { mode: 0o600 });
      }
    }
    // 把录到的返回存一份样例（列表只留前两项），给提出候选的一方参考
    const trim = (v, d = 0) => (Array.isArray(v) ? v.slice(0, 2).map((x) => trim(x, d + 1)) : v && typeof v === 'object' && d < 6 ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, trim(x, d + 1)])) : v);
    fs.writeFileSync(path.join(dir, 'seeds.json'), JSON.stringify(Object.fromEntries([...seeds].map(([k, v]) => [k, { status: v.status, body: v.json !== undefined ? trim(v.json) : '(not JSON)' }])), null, 2) + '\n');
    const ignore = [...(noise.box && !noise.sizeDiffers ? [noise.box] : []), ...volatile.boxes].map((b) => ({ x0: b.x0 - 4, y0: b.y0 - 4, x1: b.x1 + 4, y1: b.y1 + 4 }));
    const PIXEL_LIMIT = 0.0002; // 不同像素占比低于万分之二视为相同（抗锯齿之类的细小差别）
    // 两次渲染是否一样，以及不一样在哪里
    // full=true 时三项都比（用于和正常页面比，报告里要写差在哪里）；
    // 否则结构或文字已经不同就不再比截图：截图比较最慢，而它只在前两项都相同时才起决定作用。
    const compare = async (x, y, full) => {
      const why = [];
      if (x.fp.tree !== y.fp.tree) why.push('structure');
      if (x.fp.fullText !== y.fp.fullText) why.push('text');
      if (why.length && !full) return { same: false, why, pixelRatio: null };
      if (!x.png || !y.png) return { same: !x.png && !y.png && why.length === 0, why: x.png || y.png ? [...why, 'no screenshot'] : why, pixelRatio: null };
      if (x.png && y.png && x.png.equals(y.png)) return { same: why.length === 0, why, pixelRatio: 0 };
      const px = await pixelDiff(helper, x.png, y.png, [...ignore, ...[...(x.fp.messageBoxes || []), ...(y.fp.messageBoxes || [])].map((b) => ({ x0: b.x0 - 12, y0: b.y0 - 12, x1: b.x1 + 12, y1: b.y1 + 12 }))]);
      if (px.sizeDiffers || px.ratio > PIXEL_LIMIT) why.push('pixels');
      return { same: why.length === 0, why, pixelRatio: Number((px.ratio || 0).toFixed(5)) };
    };

    compareWithBase = (run) => compare({ fp: base.fp, png: base.png }, run, !lean);
    compareRuns = (x, y) => compare(x, y, false);
    // 候选一：通用清单，直接从录到的返回套出来
    const candidates = [];
    const invalid = [];
    if (!opt['no-checklist']) for (const [k, s] of seeds) {
      candidates.push({ id: `pending ${k}`, source: 'checklist', kind: 'loading', mutate: { key: k, kind: 'pending' } });
      if (virtual) candidates.push({ id: `timeout ${k}`, source: 'checklist', kind: 'timeout', mutate: { key: k, kind: 'pending', afterLimit: true } });
      candidates.push({ id: `http500 ${k}`, source: 'checklist', kind: 'error', mutate: { key: k, kind: 'status', status: 500 } });
      candidates.push({ id: `http403 ${k}`, source: 'checklist', kind: 'forbidden', mutate: { key: k, kind: 'status', status: 403 } });
      if (s.json !== undefined) for (const p of arrayPaths(s.json)) { const e = emptyList(s.json, p); candidates.push({ id: `empty ${k} ${p || '(root)'}`, source: 'checklist', kind: 'empty', linked: e.linked, mutate: { key: k, kind: 'body', body: e.body } }); }
    }
    // States that no response decides: a narrower window, and the address of the page without one of its parameters.
    if (!opt['no-checklist']) {
      // the backend as a whole is down: every request of the page fails at once (one request alone is tried above)
      if (seeds.size >= 2) candidates.push({ id: 'all http500', source: 'checklist', kind: 'error-all', mutate: { key: null, kind: 'all', status: 500 } });
      for (const w of cfg.narrowWidths || [768]) candidates.push({ id: `narrow ${w}px`, source: 'checklist', kind: 'viewport', mutate: { key: null, kind: 'none', viewport: { width: w, height: 900 } } });
      for (const who of Object.keys(identities)) {
        const rec = await open(null, { kind: 'none', identity: who }, null);
        if (rec.budgetSkipped || rec.hung) { invalid.push({ id: `as ${who}`, why: 'the page could not be recorded for this account' }); continue; }
        const own = new Map();
        for (const s of rec.seen) if (!own.has(s.key) && stubs[s.key] === undefined) own.set(s.key, s);
        candidates.push({ id: `as ${who}`, source: 'checklist', kind: 'identity', mutate: { key: null, kind: 'none', identity: who, seeds: own } });
      }
      const [pathPart, query] = route.split('?');
      const params = query ? query.split('&').filter(Boolean) : [];
      for (const p of params) candidates.push({ id: `url without ${p.split('=')[0]}`, source: 'checklist', kind: 'url', mutate: { key: null, kind: 'none', url: cfg.base + pathPart + (params.length > 1 ? `?${params.filter((x) => x !== p).join('&')}` : '') } });
      // a number at the end of the path names one object (a detail page): the same page for an object that does not exist
      if (/\/\d+$/.test(pathPart)) candidates.push({ id: 'url unknown id', source: 'checklist', kind: 'url', mutate: { key: null, kind: 'none', url: cfg.base + pathPart.replace(/\d+$/, '987654321') + (query ? `?${query}` : '') } });
    }
    // 没有对应到接口的静态分析条件（这条来源已移除，字段保留以维持报告格式）
    const unmapped = [];

    // 候选二：外部给的候选文件（静态分析导出的、LLM 提出的），格式见 references/candidate-format.md
    if (opt.candidates) {
      const ext = external[route] || [];
      const findKey = (ep) => {
        if (!ep) return null;
        const [m, pth] = ep.includes(' ') ? ep.split(' ') : [null, ep];
        const clean = pth.replace(/\{[^}]*\}.*$/, '').replace(/^\.\//, '/');
        // the exact path first, then a path that ends with it, then one that contains it: "/users" must not pick "/users/me"
        const keys = [...seeds.keys()].filter((k) => !m || k.startsWith(m.toUpperCase()));
        const pathOf = (k) => k.split(' ')[1];
        return keys.find((k) => pathOf(k) === clean) || keys.find((k) => pathOf(k).endsWith(clean)) || keys.find((k) => pathOf(k).includes(clean)) || null;
      };
      ext.forEach((c, i) => {
        const id = `${c.source || 'ext'}:${c.id || i}`;
        const mergedIds = (c._mergedIds || []).length > 1 ? c._mergedIds : undefined;
        const base0 = { id, source: c.source || 'ext', kind: c.kind || 'custom', why: c.why || '', target: c.target || null, expect: c.expect || null,
          ...(mergedIds ? { mergedIds } : {}) };
        const reject = (why) => invalid.push({ id, why, ...(mergedIds ? { mergedIds } : {}) });
        const actions = (c.actions || []).map((a) =>
          c.source === 'click' && typeof a.click === 'string' && a.click.startsWith('[data-uxb~=')
            ? { ...a, repeatedBlock: true } : a);
        if (c.scenario) {
          if (!singleRoute(c.scenario)) {
            reject('all steps must stay on a single page');
            return;
          }
          const mutate = scenarioInput(c);
          if (c.scenario.fixture?.inferred) {
            try { mutate.runtime = replay(c.scenario, seeds); }
            catch (e) { reject(String(e.message)); return; }
          }
          return candidates.push({ ...base0, mutate });
        }
        let key = findKey(c.endpoint);
        if (c.endpoint && !key) { reject(`endpoint not observed: ${c.endpoint}`); return; }
        if (c.pending) return candidates.push({ ...base0, mutate: { key, kind: 'pending', actions } });
        if (c.abort) return candidates.push({ ...base0, mutate: { key, kind: 'abort', actions } });
        if (c.status) return candidates.push({ ...base0, mutate: { key, kind: 'status', status: c.status, body: c.statusBody, actions } });
        if (c.body !== undefined) return candidates.push({ ...base0, mutate: { key, kind: 'body', body: c.body, actions } });
        if (c.rowField) {
          // 把某个列表第一行的某个字段改成指定的值：在录到的返回里找含有这个字段的列表
          for (const [k, s] of seeds) {
            if (key && k !== key) continue;
            if (s.json === undefined) continue;
            const ap = arrayPaths(s.json).find((ap0) => { let cur = s.json; for (const kk of ap0 ? ap0.split('.') : []) cur = cur[kk]; return cur[0] && typeof cur[0] === 'object' && c.rowField.field in cur[0]; });
            if (ap === undefined) continue;
            const body = setPath(s.json, `${ap ? `${ap}.` : ''}0.${c.rowField.field}`, c.rowField.value);
            return candidates.push({ ...base0, mutate: { key: k, kind: 'body', body, actions } });
          }
          reject(`no list with field ${c.rowField.field}`); return undefined;
        }
        if (c.set) {
          if (!key && seeds.size === 1) key = [...seeds.keys()][0];
          if (!key || seeds.get(key).json === undefined) { reject('set needs an observed JSON endpoint'); return undefined; }
          let body = seeds.get(key).json;
          let container = false;
          const added = [];
          for (const st of c.set) {
            const tries = [st.path, `data.${st.path}`, st.path.replace(/^data\./, '')].filter((x, j, arr) => arr.indexOf(x) === j);
            let usable = tries.find((x) => hasPath(body, x));
            if (usable === undefined) {
              // 录到的返回里没有这个字段：只要它所在的对象存在，就允许新增（例如给一个 200 的返回加上业务错误信息），并在记录里注明
              const parentOf = (x) => x.split('.').slice(0, -1).join('.');
              const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
              const valueAt = (x) => x.split('.').filter(Boolean).reduce((cur, k) => (cur === null || typeof cur !== 'object' ? undefined : cur[k]), body);
              usable = tries.find((x) => isObj(valueAt(parentOf(x))));
              if (usable === undefined) { reject(`field not in response: ${st.path}`); return undefined; }
              added.push(usable);
            }
            if (st.value === null) {
              const old = usable.split('.').reduce((value, k) => value?.[k], body);
              if (old && typeof old === 'object') container = true;
            }
            body = setPath(body, usable, st.value);
            if (c.set.length === 1 && !added.length) c.usable = usable;
          }
          // one value of one field made very long or very large: such candidates of an endpoint are first tried together (see screening)
          const field = c.source === 'shape' && c.usable && !actions.length && ['shape-long', 'shape-huge'].includes(c.kind) ? { key, path: c.usable, value: c.set[0].value } : null;
          return candidates.push({ ...base0, container, valuePath: c.usable || (c.set.length === 1 ? added[0] : null), ...(added.length ? { addedFields: added } : {}), ...(field ? { field } : {}), mutate: { key, kind: 'body', body, actions } });
        }
        if (actions.length || (c.respond || []).length) return candidates.push({ ...base0, mutate: { key: null, kind: 'none', actions } });
        reject('nothing to do'); return undefined;
      });
      for (const cand of candidates) { const src = ext.find((c, i) => `${c.source || 'ext'}:${c.id || i}` === cand.id); if (src && Array.isArray(src.respond) && src.respond.length) cand.mutate.respond = src.respond; }
    }

    // Screening. Making one text very long or one number very large changes one place of the page. Instead of one
    // render per field, the fields of an endpoint are changed in one render: each field in a row of its own when it
    // is a field of list rows, each value carrying a number. Then, per field:
    //   its number is on the page and no check complains about it  -> done, the field is not rendered on its own
    //   its number is not on the page                               -> not known yet: the value sat in another row than
    //                                                                  the one the field is changed in on its own. Such
    //                                                                  fields are then changed together where they belong
    //                                                                  (first row, the values of their own candidates):
    //                                                                  the page is the normal page and no check complains
    //                                                                  -> done, none of them changes anything; otherwise
    //                                                                  the group is halved, down to one field on its own
    //   a check complains about the place its number is in          -> rendered on its own as before
    // This holds only while the fields leave each other alone. A problem that carries no number (a neighbour pushed
    // out of its box, a script error, a blank page), or content of the normal page that is gone (one value broke
    // the table all the others are in), cannot be put down to one field: the group is halved and each half tried
    // again. A field left alone at the end is rendered on its own.
    const groups = new Map();
    for (const c of candidates) if (c.field && fast) { if (!groups.has(c.field.key)) groups.set(c.field.key, []); groups.get(c.field.key).push(c); }
    const GONE_LIMIT = 0.05;   // share of the elements of the normal page that may be missing when fields are changed together
    const seenOnPage = new Map(); // candidate id -> whether its value was on the page
    const unseen = new Map();     // endpoint -> fields whose value was not on the page when the fields were spread over rows
    const cleared = new Map(); // candidate id -> id of the combined candidate that covers it (null: a part of a halved group)
    const combined = [];       // { cand, run, shot }: a combined render that is clean becomes a state of its own
    let tagNo = 0;
    const tagged = (c) => {
      tagNo += 1;
      if (typeof c.field.value === 'number') { const v = Number(`9876543210${String(tagNo).padStart(5, '0')}`); return { c, value: v, re: new RegExp(String(v).split('').join('[,.\\s\u00a0\u202f]?')) }; }
      const tag = `F${String(tagNo).padStart(4, '0')}x`;
      return { c, value: tag + String(c.field.value).slice(tag.length), re: new RegExp(tag) };
    };
    const spread = (json, fields) => {
      let body = JSON.parse(JSON.stringify(json));
      const at = (o, segs) => segs.reduce((cur, k) => (cur === null || typeof cur !== 'object' ? undefined : cur[k]), o);
      const used = new Map(); // list path -> rows already taken
      for (const f of fields) {
        const segs = f.c.field.path.split('.');
        const i = segs.findIndex((s2, j) => s2 === '0' && Array.isArray(at(body, segs.slice(0, j))));
        if (i < 0) { body = setPath(body, f.c.field.path, f.value); continue; }
        const lp = segs.slice(0, i).join('.'); const rest = segs.slice(i + 1).join('.');
        const rows = at(body, segs.slice(0, i)); const taken = used.get(lp) || new Set(); used.set(lp, taken);
        const has = (r) => !rest || hasPath(r, rest);
        let n = rows.findIndex((r, j) => !taken.has(j) && has(r));
        if (n < 0) { // more fields than rows: one more row, a copy of a row that has the field
          const src = rows.find(has); if (!src) continue;
          const copy = JSON.parse(JSON.stringify(src)); if (copy && typeof copy.id === 'number') copy.id = 100000 + rows.length;
          rows.push(copy); n = rows.length - 1;
        }
        taken.add(n);
        body = setPath(body, [lp, n, rest].filter((x) => x !== '').join('.'), f.value);
      }
      return body;
    };
    // Splitting a failed batch repeatedly can take more sequential rounds than
    // trying all remaining mutations independently. Never discard a candidate
    // on this basis: leave the unconfirmed ones in the ordinary queue.
    const directAfterConflict = (fields, limit) => {
      if (!opt['bounded-screening'] || !opt['no-checklist'] || !stable ||
          active.length !== 1 || jobs < 2 || fields.length > limit) return false;
      (metrics.directFields ??= []).push(fields.map(f => f.c.id));
      return true;
    };
    const screen = async (key, fields, shot) => {
      if (fields.length < 2) return;
      const body = spread(seeds.get(key).json, fields);
      const run = await open(seeds, { key, kind: 'body', body }, shot);
      const drop = () => { if (shot) { fs.rmSync(path.join(dir, `${shot}.png`), { force: true }); fs.rmSync(path.join(dir, `${shot}.html`), { force: true }); const k = frozenRuns.findIndex((x) => x.shot === shot); if (k >= 0) frozenRuns.splice(k, 1); } };
      if (run.budgetSkipped) return;
      const probs = run.hung || !run.checks ? null : newProblems(base.checks, run.checks, base.errors, run.errors, false);
      const stray = probs ? probs.filter((p) => !fields.some((f) => f.re.test(p.detail || ''))) : [];
      const gone = probs ? diffSize(base.fp.lines, run.fp.lines).removed / Math.max(1, base.fp.lines.length) : 1;
      if (!probs || stray.length || gone > GONE_LIMIT) {
        drop();
        console.log(`${route}  screening: ${fields.length} fields of ${key} disturb each other (${!probs ? 'page not readable' : stray.length ? [...new Set(stray.map((p) => `${p.check}: ${String(p.detail).slice(0, 70)}`))].slice(0, 3).join(' | ') : `${Math.round(gone * 100)}% of the normal page is gone`})`);
        if (directAfterConflict(fields, 2 * jobs)) return;
        const mid = fields.length >> 1;
        await Promise.all([screen(key, fields.slice(0, mid), null), screen(key, fields.slice(mid), null)]);
        return;
      }
      const text = run.fp.fullText || '';
      const clean = fields.filter((f) => !probs.some((p) => f.re.test(p.detail || '')));
      const ok = clean.filter((f) => f.re.test(text));
      for (const f of clean) if (!f.re.test(text)) { if (!unseen.has(key)) unseen.set(key, []); unseen.get(key).push(f); }
      console.log(`${route}  screening: ${key}: ${fields.length} fields together -> ${ok.length} clear, ${fields.filter((f) => !f.re.test(text)).length} not on the page, ${fields.filter((f) => probs.some((p) => f.re.test(p.detail || ''))).length} with a problem of their own (${[...new Set(probs.map((p) => p.check))].join(', ')})`);
      if (!ok.length) { drop(); return; }
      const id = `shape:combined ${key}${shot ? '' : ` (${fields[0].c.field.path} ...)`}`;
      const shown = new Set(fields.filter((f) => f.re.test(text)).map((f) => f.c.id));
      for (const f of ok) seenOnPage.set(f.c.id, true);
      if (shot && shown.size) combined.push({ shot, run, cand: { id, source: 'shape', kind: 'shape-combined', why: `${fields.length} fields of this response very long or very large at once, each list field in a row of its own`, fields: fields.map((f) => f.c.field.path), mutate: { key, kind: 'body', body } } });
      if (shot && !shown.size) drop();
      for (const f of ok) cleared.set(f.c.id, shot && shown.size ? id : null);
    };
    const prefetched = new Map([...transitionTasks].map(([i, task]) => [candidates[i], task]));
    overlap = !!opt['overlap-screening'] && !paths?.[route] && !!opt['no-checklist'] && !opt['depth-seconds'] &&
      active.length === 1 && stable && jobs > 1 && candidates.every(c => c.source === 'shape' &&
        !c.expect && !c.target && !c.mutate.actions?.length && !c.mutate.scenario) &&
      [...groups.values()].some(group => group.length > 1);
    const screening = Promise.all([...groups].map(([key, list], i) => screen(key, list.map(tagged), `g${String(i + 1).padStart(2, '0')}`)));
    if (overlap) {
      // Only the prefix preceding the first screenable field has stable shot
      // numbers before the screening result. Nulls never enter variant pruning.
      const eligible = candidates.slice(0,candidates.findIndex(c => c.field));
      const ranked = require('./risk-order').rank(eligible);
      for (const {index} of ranked) {
        const c = candidates[index];
        if (c.kind !== 'shape-null' || c.mutate.kind !== 'body') continue;
        const shot = 'c' + String(index + 1).padStart(2,'0');
        prefetched.set(c,open(seeds,c.mutate,shot).then(run => ({run}),error => ({error})));
        if (prefetched.size >= jobs) break;
      }
      (metrics.overlappedFields ??= {})[route] = [...prefetched.keys()].map(c => c.id);
    }
    await screening;
    const together = async (key, fields) => {
      let body = seeds.get(key).json;
      for (const f of fields) body = setPath(body, f.c.field.path, f.c.field.value);
      const run = await open(seeds, { key, kind: 'body', body }, null);
      if (run.budgetSkipped) return;
      const probs = run.hung || !run.checks ? null : newProblems(base.checks, run.checks, base.errors, run.errors, false);
      if (probs && !probs.length && run.png && (await compareWithBase({ fp: run.fp, png: run.png })).same) {
        for (const f of fields) { seenOnPage.set(f.c.id, false); cleared.set(f.c.id, null); }
        return;
      }
      if (fields.length < 2 || directAfterConflict(fields, jobs)) return;
      const mid = fields.length >> 1;
      await Promise.all([together(key, fields.slice(0, mid)), together(key, fields.slice(mid))]);
    };
    await Promise.all([...unseen].map(([key, list]) => together(key, list)));
    const screenedOut = candidates.filter((c) => cleared.has(c.id));
    if (screenedOut.length) {
      console.log(`${route}  screening: ${[...groups.values()].reduce((n, l) => n + l.length, 0)} long/large field candidates in ${groups.size} group(s) -> ${screenedOut.length} need no render of their own`);
      for (let i = candidates.length - 1; i >= 0; i -= 1) if (cleared.has(candidates[i].id)) candidates.splice(i, 1);
      for (const x of combined) candidates.push(x.cand);
    }

    const baseUnits = new Set(unitsOf(base.fp));
    const states = [{ id: 'baseline', problems: base.checks?.ux || [], checks: base.checks, errors: base.errors, frozen: base.frozen, fp: base.fp, png: base.png, from: ['baseline'], diff: { removed: 0, added: 0, ratio: 0 }, vsBaseline: { same: true, why: [], pixelRatio: 0 } }];
    const results = [];
    const skippedByBudget = [];
    const dropped = [];
    // 候选之间互不影响（各用各的浏览器环境），所以同时渲染 jobs 个；
    // 渲染完再按候选原来的顺序逐个归并，结果与一个一个渲染时相同。
    const done = new Map(combined.map((x) => [x.cand, x]));
    const shots = candidates.map((c, i) => (done.has(c) ? done.get(c).shot : `c${String(i + 1).padStart(2, '0')}`));
    const runs = new Array(candidates.length);
    const append = pair => {
      if (pair.some(c => c.scenario.steps.some(s => s.route !== undefined && s.route !== route))) return false;
      let added;
      try {
        added = pair.map(c => ({
          id: 'function:' + c.id, source: 'function', kind: 'custom', why: c.why,
          mutate: { key: null, kind: 'none', actions: c.actions, scenario: c.scenario, runtime: replay(c.scenario, seeds) },
        }));
      } catch { return false; }
      for (const c of added) {
        candidates.push(c);
        shots.push('c' + String(candidates.length).padStart(2, '0'));
      }
      return true;
    };
    const planner = paths?.[route] && require('./function-scheduler').create(paths[route], candidates, append);
    if (planner) (metrics.scheduling ??= {})[route] = planner.report;
    // Explicit plans, time budgets and independent replays keep their original execution semantics.
    const shared = functionalOnly && planner && !opt['depth-seconds'] && !opt['no-prefix-reuse']
      ? prefix.groups(candidates, paths[route].risks) : new Map();
    if (shareRetries && planner) {
      for (const [i, group] of prefix.retryGroups(candidates, paths[route].risks)) shared.set(i, group);
    }
    const followers = [];
    const runGroup = async group => {
      const { leader, scenario, indices, actions } = group;
      const info = { route, ids: indices.map(i => candidates[i].id.slice('function:'.length)) };
      (metrics.prefixGroups ??= []).push(info);
      if (group.prefix !== undefined) {
        const first = group.prefix;
        info.kind = 'write-retry';
        const run = await open(seeds, { ...candidates[leader].mutate, captureFailure: true }, shots[leader]);
        runs[leader] = run;
        if (run.failureRun) {
          runs[first] = run.failureRun;
          fs.writeFileSync(path.join(dir, shots[first] + '.png'), run.failureRun.png);
          delete run.failureRun;
          info.savedOpens = 1;
        } else {
          info.fallback = true;
          info.savedOpens = 0;
          runs[first] = await open(seeds, candidates[first].mutate, shots[first]);
        }
        return;
      }
      const result = await open(seeds, { kind: 'none', key: null, actions, scenario }, shots[leader]);
      const branches = prefix.split(group, result);
      if (branches) {
        info.savedOpens = indices.length - 1;
        for (const [i, run] of branches) runs[i] = run;
      } else {
        // Keep the failed trial's images separate; an existing screenshot may already refer to one.
        info.savedOpens = 0;
        info.fallback = true;
        shots[leader] += '-retry';
        await Promise.all(indices.map(async i => {
          runs[i] = await open(seeds, candidates[i].mutate, shots[i]);
        }));
      }
    };
    const adaptiveVariants = fast && opt['risk-stop'] && stable && !planner;
    const ranked = (opt['risk-order'] || adaptiveVariants) && !planner && !candidates.some(c => c.mutate.scenario)
      ? require('./risk-order').rank(candidates) : null;
    if (ranked) (metrics.priority ??= {})[route] = ranked.map(({index, score, reason}) => ({ shot: shots[index], score, reason }));
    const deferred = adaptiveVariants && ranked ? require('./risk-order').variants(candidates) : new Map();
    const writeOptions = adaptiveVariants && ranked ? require('./risk-order').writeVariants(candidates) : new Map();
    for (const [i, option] of writeOptions) deferred.set(i,[option.control]);
    // Only the two generated, adjacent, action-free checklist entries are
    // interchangeable before the timeout. Retain separate ids and merge order.
    const timeoutPairs = new Map();
    if (opt['share-timeouts'] && virtual && !planner && !opt['depth-seconds']) {
      const reason = !stable || baselineTries !== 1 || !(noise.ratio <= 0.02)
        ? 'unstable-baseline' : !base.replayComplete ? 'incomplete-replay' : null;
      if (reason) (metrics.timeoutFallbacks ??= {})[route] = reason;
      else for (let i = 1; i < candidates.length; i++) {
        const a = candidates[i-1], b = candidates[i];
        if (a.source === 'checklist' && b.source === 'checklist' &&
            a.kind === 'loading' && b.kind === 'timeout' && b.mutate.afterLimit &&
            a.mutate.kind === 'pending' && b.mutate.kind === 'pending' &&
            a.mutate.key === b.mutate.key && !a.mutate.actions && !b.mutate.actions) {
          timeoutPairs.set(i,i-1);
        }
      }
    }
    const pendingShots = new Set(timeoutPairs.values());
    const budgetOrder = opt['depth-seconds'] && candidates.every(c => c.mutate?.scenario?.budgetGroup)
      ? groupOrder(candidates, c => c.mutate.scenario.budgetGroup) : null;
    const initial = budgetOrder ? budgetOrder.map(index => ({ index })) : timeoutPairs.size || deferred.size
      ? (ranked || candidates.map((_,index)=>({index}))).filter(x => !deferred.has(x.index) && !pendingShots.has(x.index))
      : ranked;
    const skippedByRisk = [];
    let next = 0;
    await Promise.all(Array.from({ length: Math.min(jobs, candidates.length) }, async () => {
      while (true) {
        const i = planner ? planner.take() : initial ? initial[next++]?.index : next++;
        if (i === undefined || i >= candidates.length) return;
        const start = Date.now(), c = candidates[i];
        if (timeoutPairs.has(i)) {
          const prev = timeoutPairs.get(i);
          const late = await open(seeds, { ...c.mutate, pendingShot: shots[prev] }, shots[i]);
          const early = late.pendingRun;
          delete late.pendingRun;
          runs[i] = late;
          if (early?.png && early.checks) {
            runs[prev] = early;
            metrics.sharedTimeouts = (metrics.sharedTimeouts || 0) + 1;
          } else {
            runs[prev] = await open(seeds, candidates[prev].mutate, shots[prev]);
          }
          continue;
        }
        const group = shared.get(i);
        if (group) {
          if (group.task) {
            followers.push(group.task.then(() => planner.complete(i, runs[i], Date.now() - start)));
            continue;
          }
          group.task = runGroup(group);
          await group.task;
          planner.complete(i, runs[i], Date.now() - start);
          continue;
        }
        if (prefetched.has(c)) {
          const {run,error} = await prefetched.get(c);
          if (error) throw error;
          runs[i] = run;
          continue;
        }
        const msg = opt['light-explore'] && c.target && c.mutate.actions?.length && !c.mutate.scenario &&
          !c.expect && !c.mutate.actions.some(a => a.wait != null);
        const input = msg ? { ...c.mutate, messageTarget:c.target } : c.expect ? { ...c.mutate, expect:c.expect } : c.mutate;
        runs[i] = done.has(c) ? done.get(c).run : await open(seeds, input, shots[i]);
        if (planner) planner.complete(i, runs[i], Date.now() - start);
      }
    }));
    await Promise.all(followers);
    if (deferred.size) {
      const { unchanged, unused } = require('./risk-order');
      await Promise.all([...deferred].map(async ([i, controls]) => {
        const c = candidates[i];
        const option = writeOptions.get(i);
        if (option ? unused(runs[option.control], option.method) : controls.every(j => unchanged(runs[j], base))) {
          skippedByRisk.push({ id: c.id, controls: controls.map(j => candidates[j].id),
            reason: option ? 'no matching write method observed on this action path' :
              'two other values of this field had no visible effect' });
          runs[i] = { riskSkipped: true };
        } else {
          runs[i] = await open(seeds, c.mutate, shots[i]);
        }
      }));
    }
    // What an operation leads to. A click path that sent requests is run again with each of those requests failing,
    // never returning, or (a recorded list) returning nothing, from the click on: the page as it loaded stays normal.
    // This is where the message after an operation, its failure and its waiting state are seen, and a view reached
    // by a click (a tab, a filter) together with an empty or failed list.
    const scoped = !!opt['action-followups'];
    let derived = [];
    for (let i = 0; i < candidates.length && (scoped || derived.length < THEN_PER_PAGE); i += 1) {
      const c = candidates[i]; const r = runs[i];
      if (c.source !== 'click' || c.mutate.kind !== 'none' || c.mutate.scenario || !r || r.riskSkipped || r.budgetSkipped || r.hung || (r.actionErrors || []).length) continue;
      const requests = r.sentAfter || [];
      const picked = scoped ? followups.choose(requests, c.mutate.actions?.length || 0) : requests.slice(0, 2);
      for (const q of picked) {
        const then = (what, mutate) => derived.push({ controlId: c.id, id: `${c.id} then ${what} ${q.key}`, source: 'click', kind: 'click-then', why: `the request ${q.key} that this click path sends: ${what}`, target: null, expect: null,
          respond: scoped && !q.recorded ? [{endpoint:q.key, status:500, exact:true}] : mutate.respond,
          mutate: scoped ? {...mutate,followup:q} : mutate });
        if (scoped && !q.recorded) { then('http500', c.mutate); continue; }
        if (!q.recorded) { then('http500', { ...c.mutate, respond: [{ endpoint: q.key, status: 500, body: {}, exact: true }, ...(c.mutate.respond || [])] }); continue; }
        then('http500', { ...c.mutate, key: q.key, kind: 'status', status: 500, afterActions: true });
        then('pending', { ...c.mutate, key: q.key, kind: 'pending', afterActions: true });
        const s = seeds.get(q.key); const ap = s.json !== undefined ? arrayPaths(s.json)[0] : undefined;
        if (ap !== undefined) then('empty', { ...c.mutate, key: q.key, kind: 'body', body: emptyList(s.json, ap).body, afterActions: true });
      }
    }
    if (scoped && derived.length) {
      const planned = derived;
      derived = followups.select(planned, THEN_PER_PAGE);
      (metrics.followups ??= {})[route] = { proposed:planned.length, selected:derived.length,
        deferred:planned.filter(x=>!derived.includes(x)).map(x=>x.id) };
    }
    if (derived.length) {
      let at = candidates.length;
      candidates.push(...derived);
      for (let i = at; i < candidates.length; i += 1) shots.push(`c${String(i + 1).padStart(2, '0')}`);
      await Promise.all(Array.from({ length: Math.min(jobs, derived.length) }, async () => {
        while (at < candidates.length) { const i = at; at += 1; runs[i] = await open(seeds, candidates[i].mutate, shots[i]); }
      }));
    }
    const mergeStart = profile && performance.now();
    for (let i = 0; i < candidates.length; i += 1) {
      const cand = candidates[i];
      const shot = shots[i];
      const run = runs[i];
      runs[i] = null;
      if (run.riskSkipped) continue;
      if (run.budgetSkipped) {
        skippedByBudget.push(cand.id.slice(cand.source.length + 1));
        continue;
      }
      // Shown the same page as an earlier-finished candidate, so not frozen. When this one is the state that stays
      // (it comes first in the candidate order), the copy of the other is its copy.
      if (run.twin && !run.frozen) {
        const copy = frozenRuns.find((x) => x.shot === run.twin);
        fs.copyFileSync(path.join(dir, `${copy.shot}.html`), path.join(dir, `${shot}.html`));
        run.frozen = copy.frozen;
      }
      let same = null;
      let vsBaseline = null;
      for (const s of states) {
        const c = s.id === 'baseline' && run.sameAsBase ? run.sameAsBase : await compare(s, run, s.id === 'baseline');
        if (s.id === 'baseline') vsBaseline = c;
        if (c.same) { same = s; break; }
      }
      let outcome;
      // A candidate that shows a page already seen keeps what only it did: an error its script threw. The page looks
      // the same, the error is still an effect of this candidate and not of the one the state was first seen with.
      let own = [];
      if (same) {
        same.from.push(cand.id); outcome = same.id === 'baseline' ? 'same-as-baseline' : `merged:${same.id}`; dropped.push(shot);
        const known = new Set((same.problems || []).map((p) => `${p.check}|${p.detail}`));
        own = newProblems(base.checks, base.checks, base.errors, run.errors, failsARequest(cand)).filter((p) => !known.has(`${p.check}|${p.detail}`));
      }
      else { states.push({ id: shot, checks: run.checks, problems: run.hung ? [{ check: 'unresponsive', level: 'high', detail: run.stalled ? '页面连续两次未能在 5 秒内响应脚本探测，已提前停止本次观察。' : `the page stopped responding (no answer within ${HANG_MS / 1000} s): probably an endless loop or endless redirect` }] : newProblems(base.checks, run.checks, base.errors, run.errors, failsARequest(cand)), frozen: run.frozen, fp: run.fp, png: run.png, vsBaseline, from: [cand.id], actionErrors: run.actionErrors, diff: diffSize(base.fp.lines, run.fp.lines), finalUrl: run.finalUrl, errors: run.errors }); outcome = `new:${shot}`; }
      const targetIds = cand.target ? String(cand.target).split(/\s+/) : [];
      const visible = visibilityOf(run.fp);
      const visibleNow = new Set(visible.units);
      const targetVisible = targetIds.filter((t) => visibleNow.has(t));
      const targetReached = targetIds.length ? targetVisible.some((t) => !baseUnits.has(t)) : null;
      const targetEvidence = Object.fromEntries(targetVisible.map((t) => [t, visible.evidence[t] || { via: 'marker' }]));
      results.push({ id: cand.id, ...(cand.mergedIds ? { mergedIds: cand.mergedIds } : {}), ...(run.firstControlWaitMs ? { firstControlWaitMs:run.firstControlWaitMs } : {}), ...(run.messageWaitMs ? { messageWaitMs:run.messageWaitMs } : {}), ...(run.loadingMs >= 1500 ? { loadingAfterResponseMs: run.loadingMs } : {}), ...(run.followup ? { followup:run.followup } : {}), controlId: run.commitEvidence || run.followup ? cand.controlId : undefined, requestActivity: run.requestActivity, commitEvidence: run.commitEvidence, trace: run.trace, actionRequests: run.actionRequests, actionFailures: run.actionFailures, source: cand.source, kind: cand.kind, addedFields: cand.addedFields, key: cand.mutate.key || null, mutation: cand.mutate.kind === 'status' ? `http${cand.mutate.status}` : cand.mutate.afterLimit ? 'timeout' : cand.mutate.kind, ...(cand.mutate.afterLimit ? { timedOutAfter: run.timedOut || null } : {}), hasActions: !!(cand.mutate.actions && cand.mutate.actions.length), ...(run.mocked && run.mocked.length ? { mockedWrites: run.mocked } : {}), ...(run.skippedActions && run.skippedActions.length ? { skippedActions: run.skippedActions } : {}), ...(cand.fields ? { fields: cand.fields } : {}), ...(own.length ? { problems: own } : {}), branch: cand.branch || null, linked: cand.linked || [], outcome, actionErrors: run.actionErrors, target: cand.target || null, targetReached, targetVisible, ...(Object.keys(targetEvidence).length ? { targetEvidence } : {}), targetAlreadyVisible: targetIds.some((t) => baseUnits.has(t)), expect: run.expectResult, units: visible.units.filter((u) => !baseUnits.has(u)), lost: [...baseUnits].filter((u) => !visibleNow.has(u)) });
    }
    profile?.merge(route, mergeStart);
    for (const c of screenedOut) results.push({ id: c.id, source: c.source, kind: c.kind, key: c.mutate.key, mutation: 'body', hasActions: false, branch: null, linked: [], outcome: 'screened', shown: seenOnPage.get(c.id), coveredBy: cleared.get(c.id), reason: seenOnPage.get(c.id) ? 'the changed value is on the page and the page shows no problem with it' : 'changed where it belongs, the page is the same as the normal page and shows no problem', actionErrors: [], target: null, targetReached: null, expect: null, units: [], lost: [] });
    // the files of merged candidates go only now: a copy may have been needed above
    for (const shot of dropped) { fs.rmSync(path.join(dir, `${shot}.png`), { force: true }); fs.rmSync(path.join(dir, `${shot}.html`), { force: true }); }
    if (skippedByBudget.length) expired[route] = skippedByBudget;
    const pageReport = {
      route, url, finalUrl: base.finalUrl, stable, baselineTries, baselineUnits: [...baseUnits], noiseBox: noise.box, noiseRatio: Number((noise.ratio || 0).toFixed(5)), selfChanging: volatile.seen,
      seeds: [...seeds.values()].map((s) => ({ key: s.key, status: s.status, json: s.json !== undefined, arrays: s.json !== undefined ? arrayPaths(s.json) : [] })),
      candidates: results, unmapped, invalid, ...(skippedByRisk.length ? { skippedByRisk } : {}), ...(skippedByBudget.length ? { skippedByBudget } : {}),
      states: states.map((s) => ({ id: s.id, problems: s.problems || [], checks: s.checks ? { textLen: s.checks.textLen, busy: s.checks.busy, tableRows: s.checks.tableRows, paginationTotal: s.checks.paginationTotal, raw: s.checks.raw.length, clipped: s.checks.clipped.length, spills: s.checks.spills.length, pageScroll: s.checks.pageScroll } : null, frozen: s.frozen || null, hash: hash(s.fp.tree + s.fp.fullText), treeHash: hash(s.fp.tree), diff: s.diff, differsBy: s.vsBaseline.why, pixelRatio: s.vsBaseline.pixelRatio, actionErrors: s.actionErrors, from: s.from, toasts: s.fp.toasts, messages: s.fp.toastsEver || [], text: s.fp.text, finalUrl: s.finalUrl, errors: s.errors })).sort((a, b) => b.diff.ratio - a.diff.ratio),
    };
    if (opt['request-activity']) require('./task-impact').explainLoginReturn(pageReport);
    fs.writeFileSync(path.join(dir, 'report.json'), JSON.stringify(pageReport, null, 2) + '\n');
    console.log(`${route}: seeds=${seeds.size} stable=${stable} candidates=${candidates.length} -> states=${states.length - 1} (same-as-baseline=${results.filter((r) => r.outcome === 'same-as-baseline').length}, merged=${results.filter((r) => r.outcome.startsWith('merged')).length}) unmapped=${unmapped.length} invalid=${invalid.length}`);
    return pageReport;
  }
  profile?.ready();
  const pagesRendered = [];
  if (fast) pagesRendered.push(...await Promise.all(active.map((route) => renderRoute(route))));
  else for (const route of active) pagesRendered.push(await renderRoute(route));
  const report = pagesRendered.filter(Boolean);
  if (replayAssets) replayAssets.save();
  save(report);
  // The inventory lists marked blocks, but not one mark was seen on the normal view of any page: the source files do not
  // carry the marks (they were restored, or the dev server still serves the unmarked files). Every result that relies on
  // marks (which block is shown, clicks aimed at a marked button) would be wrong without saying so.
  // A subset may legitimately have no visible marks. Check its original endpoint baselines.
  const prior = skipped.length && opt['baseline-report'] ? JSON.parse(fs.readFileSync(opt['baseline-report'], 'utf8')) : [];
  const expectMarks = !skipped.length || prior.some((p) => active.includes(p.route) && p.baselineUnits?.length);
  if (expectMarks && inventory.some((u) => u.observable !== 'none' && u.kind !== 'message') && report.length && report.every((p) => !(p.baselineUnits || []).length)) {
    console.error('NO MARKS ON ANY PAGE: the inventory lists marked blocks, but none was seen on the normal view of any page. Mark the source again (content-inventory.js --apply, or main.py from the step "inventory") and restart the dev server if it does not reload by itself.');
    process.exitCode = 4;
  }
  // 个别情况下关浏览器会一直等不到结束；结果已经写完，最多等 10 秒
  await Promise.race([browser.close(), new Promise((r) => setTimeout(r, 10000))]);
  process.exit(process.exitCode || 0);
}

if (require.main === module) main().catch((err) => { console.error(err); process.exit(1); });
else module.exports = { fingerprintInPage, selfChangingInPage };
