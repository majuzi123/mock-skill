#!/usr/bin/env node
'use strict';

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
const path = require('path');
const { chromium } = require('playwright-core');

const { serialize, inlineHtml, snapshotIssues } = require('./freeze');
const { checksInPage, newProblems } = require('./page-checks');
// the candidate lets a request fail or never return (an error status, an aborted or pending request)
const failsARequest = (c) => { const m = c && c.mutate; const bad = (x) => !!x && (Number(x.status) >= 400 || x.abort || x.kind === 'pending' || x.kind === 'abort'); return bad(m) || (c && c.respond || []).some(bad) || !!(c && c.change && Number(c.change.status) >= 400); };
const { CELL, signatureInPage, similarity } = require('./shot-sim');

function args() {
  const out = {};
  const a = process.argv.slice(2);
  for (let i = 0; i < a.length; i += 1) if (a[i].startsWith('--')) { out[a[i].slice(2)] = a[i + 1] && !a[i + 1].startsWith('--') ? a[++i] : true; }
  return out;
}

// 在浏览器里执行：生成结构指纹。
function fingerprintInPage() {
  const SKIP = new Set(['SCRIPT', 'STYLE', 'LINK', 'META', 'NOSCRIPT', 'TEMPLATE', 'BR', 'PATH', 'G', 'DEFS', 'CIRCLE', 'RECT', 'LINE', 'POLYGON', 'USE']);
  const lines = [];
  // 只看用户看得见的元素，标准和点击环节一致：不显示、隐藏、完全透明的整棵子树都不算；
  // 自身尺寸为零的元素不记入结构，但继续往下看（它的子元素可能溢出显示）。
  const hiddenTree = (el) => {
    const st = getComputedStyle(el);
    return st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse' || Number(st.opacity) === 0;
  };
  const hasBox = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const visible = (el) => !hiddenTree(el);
  const walk = (el, depth) => {
    if (SKIP.has(el.tagName.toUpperCase()) || !visible(el)) return '';
    const cls = [...el.classList].filter((c) => !/^(hover|focus|is-focus|is-hover|current-row|hover-row)/.test(c)).sort().join('.');
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    const flags = `${own ? 'T' : ''}${el.disabled ? 'D' : ''}`;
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
    if (SKIP.has(el.tagName.toUpperCase()) || !visible(el)) return;
    const cls = [...el.classList].sort().join('.');
    if (hasBox(el)) out.push(`${el.tagName.toLowerCase()}${cls ? `.${cls}` : ''}`);
    if (el.tagName.toUpperCase() === 'SVG') return;
    for (const child of el.children) flat(child, out);
  };
  const tree = walk(document.body, 0);
  flat(document.body, lines);
  // 页面上的浮层提示（消息、通知）单独记一份文字，方便人看
  const toasts = [...document.querySelectorAll('.el-message, .el-notification, .el-message-box, .ant-message-notice, .t-message')].map((e) => e.innerText.trim().slice(0, 80));
  const text = document.body.innerText.replace(/\s+/g, ' ').trim();
  // 内容清单的标记：哪些打了 data-u 的内容现在是用户看得见的
  const seen = new Set();
  for (const el of document.querySelectorAll('[data-u]')) {
    const r = el.getBoundingClientRect();
    const ok = r.width > 0 && r.height > 0 && (el.checkVisibility ? el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) : true);
    if (ok) for (const id of el.getAttribute('data-u').split(' ')) seen.add(id);
  }
  // 浮层里的文字（提示、通知、确认框）单独取全，用来对上脚本里弹出的提示
  const overlayText = [...document.querySelectorAll('.el-message, .el-notification, .el-message-box, .el-popconfirm, .el-popper, .el-popover, .el-tooltip__popper')].filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && (e.checkVisibility ? e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) : true); }).map((e) => e.innerText).join(' ');
  const toastsEver = (window.__uxMsgs || []).slice();
  return { tree, lines, toasts, toastsEver, textLen: text.length, text: text.slice(0, 200), fullText: text, units: [...seen], overlayText };
}

// 在一个空白页里比较两张截图。返回不同像素的占比和它们所在的矩形。ignore 是不参与比较的矩形列表。
async function pixelDiff(helper, a, b, ignore) {
  if (!a || !b) return { ratio: 1, box: null, sizeDiffers: true };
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

async function main() {
  const opt = args();
  const cfg = JSON.parse(fs.readFileSync(opt.config, 'utf8'));
  const outDir = path.resolve(opt.out || 'explore-out');
  fs.mkdirSync(outDir, { recursive: true });
  const pages = opt.pages ? String(opt.pages).split(',') : cfg.pages;
  const isApi = (req) => ['xhr', 'fetch'].includes(req.resourceType()) && !/\.(js|ts|vue|css|map|svg|png|json5?)(\?|$)/.test(new URL(req.url()).pathname.replace(/\.json$/, cfg.jsonIsApi ? '' : '.json'))
    && !/sockjs|__vite|hot-update/.test(req.url());
  const keyOf = (req) => `${req.method()} ${new URL(req.url()).pathname}`;
  const settle = cfg.settle || 1200;
  // 内容清单（content-inventory.js 的产出）：有它时，每次渲染都记录哪些内容显示出来了
  const inventory = opt.inventory ? JSON.parse(fs.readFileSync(opt.inventory, 'utf8')).units : [];
  // 靠文字认出来的内容：脚本里弹出的提示，以及被组件库挪走的气泡（标记带不过去）
  const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const messageUnits = inventory.filter((u) => u.observable === 'text' && (u.text || u.pattern)).map((u) => ({ id: u.id, re: new RegExp((u.pattern && u.pattern.length ? u.pattern : [u.text]).map(esc).join('[\\s\\S]{0,60}?')) }));
  const unitsOf = (fp) => {
    const out = new Set(fp.units || []);
    const hay = `${fp.overlayText || ''} ${(fp.toasts || []).join(' ')} ${(fp.toastsEver || []).join(' ')}`;
    for (const u of messageUnits) if (u.re.test(hay)) out.add(u.id);
    return [...out].sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)));
  };

  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome', headless: true });
  const helper = await (await browser.newContext()).newPage();
  const stubs = cfg.stubs || {};
  let storageState;
  // 每次打开页面都用一个全新的浏览器环境，并恢复登录后的状态：
  // 否则某个候选（例如让用户信息接口返回 403）把登录态清掉，会影响后面所有候选。
  const newContext = async () => {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, storageState });
    // the error / warning layer a dev server draws over the page is not part of the product and must not catch clicks
    await ctx.addInitScript(() => {
      const hide = () => { if (!document.documentElement || document.getElementById('__ux_no_dev_overlay')) return; const st = document.createElement('style'); st.id = '__ux_no_dev_overlay'; st.textContent = '#webpack-dev-server-client-overlay, #rspack-dev-server-client-overlay, vite-error-overlay, vite-plugin-checker-error-overlay { display: none !important; pointer-events: none !important; }'; document.documentElement.appendChild(st); };
      hide(); document.addEventListener('DOMContentLoaded', hide);
    });
    // messages (toasts) disappear after about 3 s; one shown while the page loads is gone before the state is captured.
    // Keep the text of every message that was ever on the page.
    await ctx.addInitScript(() => {
      const SEL = '.el-message, .el-notification, .ant-message-notice, .t-message';
      window.__uxMsgs = [];
      const note = () => document.querySelectorAll(SEL).forEach((e) => { const t = (e.innerText || '').trim().slice(0, 80); if (t && !window.__uxMsgs.includes(t)) window.__uxMsgs.push(t); });
      const start = () => new MutationObserver(note).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
      if (document.documentElement) start(); else document.addEventListener('DOMContentLoaded', start);
    });
    // 项目级的固定返回（没有后端的项目用它顶替登录、用户信息等接口）
    await ctx.route('**/*', async (route) => {
      const req = route.request();
      const k = keyOf(req);
      if (isApi(req) && stubs[k] !== undefined) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(stubs[k]) });
      return route.fallback();
    });
    return ctx;
  };
  if (cfg.login) {
    const context = await newContext();
    const p = await context.newPage();
    await p.goto(cfg.login.url, { waitUntil: 'networkidle' }).catch(() => {});
    for (const step of cfg.login.steps || []) {
      if (step.fill) await p.fill(step.fill[0], step.fill[1]);
      if (step.click) await p.click(step.click);
      if (step.storage) await p.evaluate((kv) => { for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, typeof v === 'string' ? v : JSON.stringify(v)); }, step.storage);
      if (step.cookie) await context.addCookies(step.cookie.map((c) => ({ url: cfg.login.url, ...c })));
    }
    await p.waitForTimeout(cfg.login.wait || 2500);
    storageState = await context.storageState();
    await context.close();
  }

  const report = [];
  for (const route of pages) {
    const url = cfg.base + route;
    const slug = route.replace(/[^\w]+/g, '_').replace(/^_|_$/g, '') || 'root';
    const dir = path.join(outDir, slug);
    fs.mkdirSync(dir, { recursive: true });

    // 打开一次页面。seeds 为空时是录制；否则所有接口用 seeds 回放，mutate 指定对哪个接口做什么修改。
    const openOnce = async (seeds, mutate, shot, box) => {
      const context = await newContext();
      const page = await context.newPage();
      const seen = [];
      const errors = [];
      Object.assign(box, { context, page, seen, errors });
      page.on('pageerror', (e) => errors.push(String(e).slice(0, 160)));
      if (seeds) {
        await page.route('**/*', async (r) => {
          const req = r.request();
          if (!isApi(req)) return r.fallback();
          const k = keyOf(req);
          const seed = seeds.get(k);
          // "respond": answers for requests that are not in the recording because only an interaction sends them
          // (saving a form, deleting a row, opening a detail). Without one, such a request goes to the dev server as it is.
          if (!seed) {
            const hit = ((mutate && mutate.respond) || []).find((x) => { const [m, pth] = String(x.endpoint || '').includes(' ') ? x.endpoint.split(' ') : ['', x.endpoint || '']; const clean = pth.replace(/\{[^}]*\}.*$/, '').replace(/\/$/, ''); if (x.exact) return (!m || m.toUpperCase() === req.method()) && new RegExp(`${pth.split(/\{[^}]*\}/).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('[^/]+')}/?$`).test(new URL(req.url()).pathname); return clean && (!m || m.toUpperCase() === req.method()) && new URL(req.url()).pathname.includes(clean); });
            if (hit) return r.fulfill({ status: hit.status || 200, contentType: 'application/json', body: JSON.stringify(hit.body === undefined ? {} : hit.body) });
            return r.fallback();
          }
          if (mutate && mutate.key === k && mutate.kind !== 'none') {
            if (mutate.kind === 'pending') return; // 一直不返回
            if (mutate.kind === 'status') return r.fulfill({ status: mutate.status, contentType: 'application/json', body: JSON.stringify(mutate.body || {}) });
            if (mutate.kind === 'abort') return r.abort('failed');
            if (mutate.kind === 'body') return r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(mutate.body) });
          }
          return r.fulfill({ status: seed.status, contentType: seed.contentType || 'application/json', body: seed.text });
        });
      } else {
        page.on('response', async (resp) => {
          const req = resp.request();
          if (!isApi(req)) return;
          const text = await resp.text().catch(() => null);
          if (text === null) return;
          let json; try { json = JSON.parse(text); } catch (e) { json = undefined; }
          seen.push({ key: keyOf(req), status: resp.status(), contentType: resp.headers()['content-type'], text, json });
        });
      }
      // 什么时候截图：页面的接口都有了结果、并且之后一小段时间没有新的接口请求，再固定等 settle 毫秒。
      // 不用“网络空闲”来判断：有的开发服务器一直挂着长连接，等到空闲时 5 秒的报错提示早就消失了。
      // 所有请求都算（脚本、样式、接口），长连接除外：机器忙的时候页面脚本本身加载得慢，
      // 只盯接口会在页面还没开始发接口请求时就误以为已经稳定。
      const pending = new Set();
      let last = Date.now();
      const held = mutate && mutate.kind === 'pending' ? mutate.key : null;
      const counted = (rq) => !['websocket', 'eventsource'].includes(rq.resourceType()) && !/sockjs|__vite_ping|hot-update/.test(rq.url()) && !(isApi(rq) && keyOf(rq) === held);
      page.on('request', (rq) => { if (counted(rq)) { pending.add(rq); last = Date.now(); } });
      const done = (rq) => { if (pending.delete(rq)) last = Date.now(); };
      page.on('requestfinished', done);
      page.on('requestfailed', done);
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45000 }).catch(() => {});
      const started = Date.now();
      while (Date.now() - started < 30000 && (pending.size > 0 || Date.now() - last < 700 || Date.now() - started < 1200)) await page.waitForTimeout(100);
      await page.waitForTimeout(settle);
      // 候选要求的页面操作（点击、输入），做完再等一小段时间
      const actionErrors = [];
      for (const act of (mutate && mutate.actions) || []) {
        try {
          if (act.click) {
            // "or": a second selector, tried when the first one finds nothing to click (the mark of a button may be lost inside a component)
            const tryClick = async (sel) => {
              // Element 系列组件会在两个汉字的按钮文字中间自动加空格（“编辑”显示成“编 辑”），按文字找不到时换成带空格的再试一次
              const spaced = sel.replace(/(^text=|['"])([\u4e00-\u9fa5])([\u4e00-\u9fa5])(?=['"]|$)/g, '$1$2 $3');
              try { await page.click(sel, { timeout: 2500 }); } catch (e) {
                // 选择器的第一个匹配可能是页面上一个看不见的元素（表格组件会多渲染一份隐藏的按钮）：改成点第一个看得见的
                const first = (x) => page.locator(`${x.replace(/\s*>>\s*nth=0\s*$/, '')} >> visible=true`).first();
                try { await first(sel).click({ timeout: 2500 }); } catch (e2) { if (spaced === sel) throw e2; await first(spaced).click({ timeout: 2500 }); }
              }
            };
            try { await tryClick(act.click); } catch (e) { if (!act.or) throw e; await tryClick(act.or); }
          }
          else if (act.fill) await page.fill(act.fill[0], String(act.fill[1]), { timeout: 3000 });
          else if (act.hover) await page.hover(act.hover, { timeout: 3000 });
          // choose a file in a file input (the input may be hidden): {"upload": ["input[type=file]", {"name": "users.xlsx", "text": "..."}]}
          else if (act.upload) await page.setInputFiles(act.upload[0], { name: (act.upload[1] || {}).name || 'file.txt', mimeType: (act.upload[1] || {}).mimeType || 'application/octet-stream', buffer: Buffer.from(String((act.upload[1] || {}).text || 'x')) }, { timeout: 3000 });
          await page.waitForTimeout(act.wait || 600);
        } catch (e) { actionErrors.push(`${JSON.stringify(act)}: ${String(e).split('\n')[0].slice(0, 100)}`); }
      }
      // 候选自带的到达断言（可选），沿用第一版的四种写法；这里只认用户看得见的文字和元素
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
      const fp = await page.evaluate(fingerprintInPage).catch((e) => ({ tree: `ERROR ${e}`, lines: [], toasts: [], textLen: 0, text: '' }));
      // 程序检查：能直接量出来的问题（露出 undefined、文字被截断或撑出、整页横向滚动）
      const checks = await page.evaluate(checksInPage).catch(() => null);
      // 整页截图，冻结动画、隐藏输入光标
      const png = await page.screenshot({ fullPage: true, animations: 'disabled', caret: 'hide' }).catch(() => null);
      if (shot && png) fs.writeFileSync(path.join(dir, `${shot}.png`), png);
      // 把这个状态冻结成自包含的静态 HTML（沿用第一版的做法），供之后离线做静态检查、作为可复查的产物
      let frozen = null;
      if (shot && png && !opt['no-freeze']) {
        try {
          // 不走 normalize-snapshot：它把“div 里直接放 li”改写成 div>ul 时会丢掉外层 div 的属性，侧边栏之类的布局会错位
          const html = inlineHtml(await serialize(page));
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
      }
      const finalUrl = page.url();
      await context.close();
      return { fp, png, seen, errors, finalUrl, actionErrors, expectResult, frozen, checks };
    };

    // A changed response can leave the page in an endless loop (for example endless redirects when the route list is broken).
    // Such a page never answers evaluate() or screenshot(), so every open has a hard time limit; the state is kept as "unresponsive".
    const open = async (seeds, mutate, shot) => {
      const box = {};
      let timer;
      const limit = new Promise((res) => { timer = setTimeout(() => res('hung'), HANG_MS); });
      const r = await Promise.race([openOnce(seeds, mutate, shot, box), limit]);
      clearTimeout(timer);
      if (r !== 'hung') return r;
      let finalUrl = null; try { finalUrl = box.page.url(); } catch (e) { /* page is gone */ }
      await Promise.race([box.context ? box.context.close().catch(() => {}) : null, new Promise((res) => setTimeout(res, 5000))]);
      if (shot) { fs.rmSync(path.join(dir, `${shot}.png`), { force: true }); fs.rmSync(path.join(dir, `${shot}.html`), { force: true }); }
      console.log(`${route}  page stopped responding${mutate && mutate.key ? ` (${mutate.kind} ${mutate.key})` : ''}`);
      return { hung: true, fp: { tree: 'UNRESPONSIVE', lines: [], toasts: [], units: [], textLen: 0, text: '' }, png: null, seen: box.seen || [], errors: box.errors || [], finalUrl, actionErrors: [], expectResult: null, frozen: null, checks: null };
    };

    const rec = await open(null, null, null);
    const seeds = new Map();
    for (const s of rec.seen) if (!seeds.has(s.key) && stubs[s.key] === undefined) seeds.set(s.key, s);
    // 把录到的返回存一份样例（列表只留前两项），给提出候选的一方参考
    const trim = (v, d = 0) => (Array.isArray(v) ? v.slice(0, 2).map((x) => trim(x, d + 1)) : v && typeof v === 'object' && d < 6 ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, trim(x, d + 1)])) : v);
    fs.writeFileSync(path.join(dir, 'seeds.json'), JSON.stringify(Object.fromEntries([...seeds].map(([k, v]) => [k, { status: v.status, body: v.json !== undefined ? trim(v.json) : '(not JSON)' }])), null, 2) + '\n');
    // 正常情况打开两次：结构和文字应当相同；截图里自己会变的区域记下来，之后不参与比较。
    // 两次差得太多说明其中一次没渲染完（机器忙时会发生），这时重来，最多三轮。
    let base; let again; let noise; let stable; let baselineTries = 0;
    do {
      baselineTries += 1;
      [base, again] = baselineTries === 1 ? await Promise.all([open(seeds, null, 'baseline'), open(seeds, null, null)]) : [await open(seeds, null, 'baseline'), await open(seeds, null, null)];
      noise = await pixelDiff(helper, base.png, again.png, []);
      stable = base.fp.tree === again.fp.tree && base.fp.fullText === again.fp.fullText && !noise.sizeDiffers;
    } while ((!stable || noise.ratio > 0.02) && baselineTries < 3);
    const ignore = noise.box && !noise.sizeDiffers ? [{ x0: noise.box.x0 - 4, y0: noise.box.y0 - 4, x1: noise.box.x1 + 4, y1: noise.box.y1 + 4 }] : [];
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
      const px = await pixelDiff(helper, x.png, y.png, ignore);
      if (px.sizeDiffers || px.ratio > PIXEL_LIMIT) why.push('pixels');
      return { same: why.length === 0, why, pixelRatio: Number((px.ratio || 0).toFixed(5)) };
    };

    // 候选一：通用清单，直接从录到的返回套出来
    const candidates = [];
    const invalid = [];
    if (!opt['no-checklist']) for (const [k, s] of seeds) {
      candidates.push({ id: `pending ${k}`, source: 'checklist', kind: 'loading', mutate: { key: k, kind: 'pending' } });
      candidates.push({ id: `http500 ${k}`, source: 'checklist', kind: 'error', mutate: { key: k, kind: 'status', status: 500 } });
      candidates.push({ id: `http403 ${k}`, source: 'checklist', kind: 'forbidden', mutate: { key: k, kind: 'status', status: 403 } });
      if (s.json !== undefined) for (const p of arrayPaths(s.json)) { const e = emptyList(s.json, p); candidates.push({ id: `empty ${k} ${p || '(root)'}`, source: 'checklist', kind: 'empty', linked: e.linked, mutate: { key: k, kind: 'body', body: e.body } }); }
    }
    // 没有对应到接口的静态分析条件（这条来源已移除，字段保留以维持报告格式）
    const unmapped = [];

    // 候选二：外部给的候选文件（静态分析导出的、LLM 提出的），格式见 references/candidate-format.md
    if (opt.candidates) {
      const ext = JSON.parse(fs.readFileSync(opt.candidates, 'utf8'))[route] || [];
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
        const base0 = { id, source: c.source || 'ext', kind: c.kind || 'custom', why: c.why || '', target: c.target || null, expect: c.expect || null };
        const actions = c.actions || [];
        let key = findKey(c.endpoint);
        if (c.endpoint && !key) { invalid.push({ id, why: `endpoint not observed: ${c.endpoint}` }); return; }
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
          invalid.push({ id, why: `no list with field ${c.rowField.field}` }); return undefined;
        }
        if (c.set) {
          if (!key && seeds.size === 1) key = [...seeds.keys()][0];
          if (!key || seeds.get(key).json === undefined) { invalid.push({ id, why: 'set needs an observed JSON endpoint' }); return undefined; }
          let body = seeds.get(key).json;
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
              if (usable === undefined) { invalid.push({ id, why: `field not in response: ${st.path}` }); return undefined; }
              added.push(usable);
            }
            body = setPath(body, usable, st.value);
          }
          return candidates.push({ ...base0, ...(added.length ? { addedFields: added } : {}), mutate: { key, kind: 'body', body, actions } });
        }
        if (actions.length || (c.respond || []).length) return candidates.push({ ...base0, mutate: { key: null, kind: 'none', actions } });
        invalid.push({ id, why: 'nothing to do' }); return undefined;
      });
      for (const cand of candidates) { const src = ext.find((c, i) => `${c.source || 'ext'}:${c.id || i}` === cand.id); if (src && Array.isArray(src.respond) && src.respond.length) cand.mutate.respond = src.respond; }
    }

    const baseUnits = new Set(unitsOf(base.fp));
    const states = [{ id: 'baseline', checks: base.checks, errors: base.errors, frozen: base.frozen, fp: base.fp, png: base.png, from: ['baseline'], diff: { removed: 0, added: 0, ratio: 0 }, vsBaseline: { same: true, why: [], pixelRatio: 0 } }];
    const results = [];
    // 候选之间互不影响（各用各的浏览器环境），所以同时渲染 jobs 个；
    // 渲染完再按候选原来的顺序逐个归并，结果与一个一个渲染时相同。
    const jobs = Math.max(1, Number(opt.jobs) || 4);
    const shots = candidates.map((_, i) => `c${String(i + 1).padStart(2, '0')}`);
    const runs = new Array(candidates.length);
    let next = 0;
    await Promise.all(Array.from({ length: Math.min(jobs, candidates.length) }, async () => {
      while (next < candidates.length) { const i = next; next += 1; runs[i] = await open(seeds, candidates[i].expect ? { ...candidates[i].mutate, expect: candidates[i].expect } : candidates[i].mutate, shots[i]); }
    }));
    for (let i = 0; i < candidates.length; i += 1) {
      const cand = candidates[i];
      const shot = shots[i];
      const run = runs[i];
      runs[i] = null;
      let same = null;
      let vsBaseline = null;
      for (const s of states) {
        const c = await compare(s, run, s.id === 'baseline');
        if (s.id === 'baseline') vsBaseline = c;
        if (c.same) { same = s; break; }
      }
      let outcome;
      if (same) { same.from.push(cand.id); outcome = same.id === 'baseline' ? 'same-as-baseline' : `merged:${same.id}`; fs.rmSync(path.join(dir, `${shot}.png`), { force: true }); fs.rmSync(path.join(dir, `${shot}.html`), { force: true }); }
      else { states.push({ id: shot, checks: run.checks, problems: run.hung ? [{ check: 'unresponsive', level: 'high', detail: `the page stopped responding (no answer within ${HANG_MS / 1000} s): probably an endless loop or endless redirect` }] : newProblems(base.checks, run.checks, base.errors, run.errors, failsARequest(cand)), frozen: run.frozen, fp: run.fp, png: run.png, vsBaseline, from: [cand.id], actionErrors: run.actionErrors, diff: diffSize(base.fp.lines, run.fp.lines), finalUrl: run.finalUrl, errors: run.errors }); outcome = `new:${shot}`; }
      results.push({ id: cand.id, source: cand.source, kind: cand.kind, addedFields: cand.addedFields, key: cand.mutate.key || null, mutation: cand.mutate.kind === 'status' ? `http${cand.mutate.status}` : cand.mutate.kind, hasActions: !!(cand.mutate.actions && cand.mutate.actions.length), branch: cand.branch || null, linked: cand.linked || [], outcome, actionErrors: run.actionErrors, target: cand.target || null, targetReached: cand.target ? String(cand.target).split(/\s+/).some((t) => unitsOf(run.fp).includes(t)) : null, expect: run.expectResult, units: unitsOf(run.fp).filter((u) => !baseUnits.has(u)), lost: [...baseUnits].filter((u) => !(run.fp.units || []).includes(u) && !messageUnits.some((m) => m.id === u)) });
    }
    const pageReport = {
      route, url, finalUrl: base.finalUrl, stable, baselineTries, baselineUnits: [...baseUnits], noiseBox: noise.box, noiseRatio: Number((noise.ratio || 0).toFixed(5)),
      seeds: [...seeds.values()].map((s) => ({ key: s.key, status: s.status, json: s.json !== undefined, arrays: s.json !== undefined ? arrayPaths(s.json) : [] })),
      candidates: results, unmapped, invalid,
      states: states.map((s) => ({ id: s.id, problems: s.problems || [], checks: s.checks ? { textLen: s.checks.textLen, raw: s.checks.raw.length, clipped: s.checks.clipped.length, spills: s.checks.spills.length, pageScroll: s.checks.pageScroll } : null, frozen: s.frozen || null, hash: hash(s.fp.tree + s.fp.fullText), treeHash: hash(s.fp.tree), diff: s.diff, differsBy: s.vsBaseline.why, pixelRatio: s.vsBaseline.pixelRatio, actionErrors: s.actionErrors, from: s.from, toasts: s.fp.toasts, text: s.fp.text, finalUrl: s.finalUrl, errors: s.errors })).sort((a, b) => b.diff.ratio - a.diff.ratio),
    };
    fs.writeFileSync(path.join(dir, 'report.json'), JSON.stringify(pageReport, null, 2) + '\n');
    report.push(pageReport);
    console.log(`${route}: seeds=${seeds.size} stable=${stable} candidates=${candidates.length} -> states=${states.length - 1} (same-as-baseline=${results.filter((r) => r.outcome === 'same-as-baseline').length}, merged=${results.filter((r) => r.outcome.startsWith('merged')).length}) unmapped=${unmapped.length} invalid=${invalid.length}`);
  }
  fs.writeFileSync(path.join(outDir, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  // The inventory lists marked blocks, but not one mark was seen on the normal view of any page: the source files do not
  // carry the marks (they were restored, or the dev server still serves the unmarked files). Every result that relies on
  // marks (which block is shown, clicks aimed at a marked button) would be wrong without saying so.
  if (inventory.some((u) => u.observable !== 'none' && u.kind !== 'message') && report.length && report.every((p) => !(p.baselineUnits || []).length)) {
    console.error('NO MARKS ON ANY PAGE: the inventory lists marked blocks, but none was seen on the normal view of any page. Mark the source again (content-inventory.js --apply, or main.py from the step "inventory") and restart the dev server if it does not reload by itself.');
    process.exitCode = 4;
  }
  // 个别情况下关浏览器会一直等不到结束；结果已经写完，最多等 10 秒
  await Promise.race([browser.close(), new Promise((r) => setTimeout(r, 10000))]);
  process.exit(process.exitCode || 0);
}

main().catch((err) => { console.error(err); process.exit(1); });
