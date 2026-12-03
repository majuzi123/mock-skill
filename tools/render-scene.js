#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');
const L = require('./_lib');

function loadPlaywright() {
  for (const name of ['playwright-core', 'playwright']) {
    try { return require(name); } catch (err) { /* next */ }
  }
  return null;
}

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 1) {
    const item = argv[i];
    if (item.startsWith('--')) {
      const key = item.slice(2);
      const next = argv[i + 1];
      if (next && !next.startsWith('--')) { out[key] = next; i += 1; } else out[key] = true;
    }
  }
  return out;
}

function endpointMap(root) {
  const file = path.join(root, 'preview/mocks/endpoints.json');
  return fs.existsSync(file) ? L.readJson(file) : {};
}

function patchFor(scene, name, map) {
  const raw = (scene.cgi || {})[name];
  if (!raw) return null;
  const base = map[name] || {};
  const pathPattern = raw.path || base.path || (name.startsWith('/') ? name : null);
  if (!pathPattern) return null;
  return {
    pattern: `**${pathPattern}`,
    method: raw.method || base.method || 'GET',
    status: raw.status || base.status || 200,
    headers: { 'content-type': 'application/json', ...(base.headers || {}), ...(raw.headers || {}) },
    body: raw.body !== undefined ? raw.body : (raw.data !== undefined ? { code: 0, data: raw.data } : raw),
    delayMs: raw.delayMs || 0,
  };
}

function assertScene(scene, page) {
  return page.evaluate(async (assertion) => {
    if (!assertion) return { ok: true, detail: '未配置断言' };
    if (assertion.textContains) {
      const text = document.body.innerText || '';
      return { ok: text.includes(assertion.textContains), detail: `textContains=${assertion.textContains}` };
    }
    if (assertion.textMissing) {
      const text = document.body.innerText || '';
      return { ok: !text.includes(assertion.textMissing), detail: `textMissing=${assertion.textMissing}` };
    }
    if (assertion.selectorExists) {
      const found = Boolean(document.querySelector(assertion.selectorExists));
      return { ok: found, detail: `selectorExists=${assertion.selectorExists}` };
    }
    if (assertion.selectorText) {
      const el = document.querySelector(assertion.selectorText.selector);
      return { ok: Boolean(el) && (el.innerText || '').includes(assertion.selectorText.contains), detail: 'selectorText' };
    }
    return { ok: false, detail: '未知断言类型' };
  }, scene.assert || null);
}

async function act(page, actions) {
  for (const action of actions || []) {
    if (action.wait !== undefined) { await page.waitForTimeout(Number(action.wait)); continue; }
    if (action.click) { await page.locator(action.click).first().click(); continue; }
    if (action.fill) { await page.locator(action.fill).first().fill(String(action.value ?? '')); continue; }
    if (action.type) { await page.locator(action.type).first().type(String(action.value ?? '')); continue; }
    if (action.hover) { await page.locator(action.hover).first().hover(); continue; }
    if (action.blur) { await page.locator(action.blur).first().blur(); continue; }
    if (action.text) { await page.getByText(action.text).first().click(); continue; }
    if (action.eval) { await page.evaluate(action.eval); continue; }
    throw new Error(`未知动作: ${JSON.stringify(action)}`);
  }
}

async function serialize(page) {
  return page.evaluate(async () => {
    const toData = async (url) => {
      try {
        const response = await fetch(url);
        if (!response.ok) return null;
        const blob = await response.blob();
        return await new Promise((resolve) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.readAsDataURL(blob);
        });
      } catch (err) { return null; }
    };

    const sheets = [];
    for (const link of document.querySelectorAll('link[rel="stylesheet"]')) {
      let text = '';
      try { text = await (await fetch(link.href)).text(); } catch (err) { continue; }
      const urls = [...text.matchAll(/url\(\s*['"]?([^'")]+)['"]?\s*\)/g)].map((m) => m[1]);
      for (const raw of [...new Set(urls)]) {
        if (/^(data:|#)/.test(raw)) continue;
        const abs = new URL(raw, link.href).href;
        const data = await toData(abs);
        text = text.split(raw).join(data || 'about:blank');
      }
      text = text.replace(/@import\s+url\([^)]*\)\s*;?/gi, '');
      sheets.push(text);
    }

    const images = {};
    for (const img of document.images) {
      const src = img.currentSrc || img.src;
      if (!src) continue;
      const data = src.startsWith('data:') ? src : await toData(src);
      images[src] = { data, w: img.naturalWidth || img.width || 1, h: img.naturalHeight || img.height || 1 };
    }

    let html = document.documentElement.outerHTML;
    return { html, sheets, images };
  });
}

function inlineHtml(serialized) {
  let html = serialized.html;
  html = html.replace(/<script[\s\S]*?<\/script>/gi, '');
  html = html.replace(/<link[^>]+rel=["'](?:modulepreload|preload|prefetch|preconnect|dns-prefetch|icon|manifest|stylesheet)["'][^>]*>/gi, '');
  const style = serialized.sheets.map((text) => '<style>' + String(text).replace(/<\/style/gi, '<\\/style') + '</style>').join('\n');
  html = html.replace(/<\/head>/i, style + '\n</head>');
  html = html.replace(/<img\b[^>]*>/gi, (tag) => {
    const match = tag.match(/\bsrc=["']([^"']+)["']/i);
    const src = match ? match[1] : '';
    const info = serialized.images[src];
    let out = tag;
    if (info && info.data) out = out.replace(src, info.data);
    out = out.replace(/\swidth=["'][^"']*["']/i, '').replace(/\sheight=["'][^"']*["']/i, '');
    const width = info ? info.w : 1;
    const height = info ? info.h : 1;
    return out.replace(/<img/i, `<img width="${width || 1}" height="${height || 1}"`);
  });
  html = html.replace(/@import\s+url\([^)]*https?:[^)]*\)\s*;?/gi, '');
  html = html.replace(/url\(\s*['"]?https?:[^)]*\)/gi, 'none');
  html = html.replace(/(src|href)=["'](https?:)?\/\/[^"']+["']/gi, (m, key) => key + '="#"');
  return html;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const root = path.resolve(args.root || process.cwd());
  const pageId = args.page;
  const sceneId = args.scene;
  const baseUrl = args.url;
  if (!pageId || !sceneId || !baseUrl) {
    console.error('用法: render-scene.js --root <根目录> --page <页面ID> --scene <场景ID> --url <本地页面URL> [--out-prefix <前缀>]');
    process.exit(2);
  }
  const pw = loadPlaywright();
  if (!pw) {
    console.error('未安装 playwright-core；请先在 preview/tmp 下 npm install');
    process.exit(3);
  }

  const scope = L.loadScope(root);
  const spec = L.loadSpecs(root).get(pageId);
  if (!spec) throw new Error(`找不到页面规格: ${pageId}`);
  const scene = (spec.scenarios || []).find((item) => item.id === sceneId);
  if (!scene) throw new Error(`找不到场景: ${pageId} / ${sceneId}`);

  const device = scene.device || scope.device || 'pc';
  const viewport = scope.viewports?.[device] || scope.viewports?.pc || { width: 1440, height: 900, dpr: 1 };
  const map = endpointMap(root);
  const pageKey = scope.pageKeys?.[pageId] || pageId.split('/').pop();
  const htmlRel = path.join('preview/snapshots', L.htmlName(pageKey, sceneId, scene.lang, scope.defaultLang));
  const pngRel = path.join('preview/pages', L.pngName(pageKey, sceneId, scene.lang, scope.defaultLang));
  const prefix = args['out-prefix'] ? `${args['out-prefix']}--` : '';

  const browser = await pw.chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: viewport.dpr || 1,
    locale: scene.lang || 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    reducedMotion: 'reduce',
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (err) => errors.push(String(err)));

  for (const name of Object.keys(scene.cgi || {})) {
    const patch = patchFor(scene, name, map);
    if (!patch) continue;
    await page.route(patch.pattern, async (route) => {
      if (patch.delayMs) await new Promise((resolve) => setTimeout(resolve, patch.delayMs));
      await route.fulfill({
        status: patch.status,
        headers: patch.headers,
        body: typeof patch.body === 'string' ? patch.body : JSON.stringify(patch.body),
      });
    });
  }

  await page.addInitScript((data) => {
    window.__H5_SCENE__ = data;
    for (const [key, value] of Object.entries(data.kv || {})) {
      localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
    }
  }, { vars: scene.vars || {}, store: scene.store || {}, kv: scene.kv || {}, extraAttrs: scene.extraAttrs || {} });

  let target = baseUrl;
  if (scene.entry) target += (target.includes('?') ? '&' : '?') + scene.entry;
  await page.goto(target, { waitUntil: 'networkidle', timeout: 45000 });
  await page.evaluate(() => (document.fonts ? document.fonts.ready : undefined));
  await page.waitForTimeout(Number(scene.settleMs || 400));

  await act(page, scene.actions);
  const assertion = await assertScene(scene, page);
  if (!assertion.ok) {
    await browser.close();
    L.writeJson(path.join(root, 'preview/run/render-scene-report.json'), {
      ok: false, page: pageId, scene: sceneId, assertion, errors,
    });
    console.error(`断言失败: ${assertion.detail}`);
    process.exit(1);
  }
  if (errors.length) {
    await browser.close();
    L.writeJson(path.join(root, 'preview/run/render-scene-report.json'), {
      ok: false, page: pageId, scene: sceneId, assertion, errors,
    });
    console.error(`页面异常: ${errors.join('; ')}`);
    process.exit(1);
  }

  const serialized = await serialize(page);
  const html = inlineHtml(serialized);
  const htmlPath = path.join(root, htmlRel);
  fs.mkdirSync(path.dirname(htmlPath), { recursive: true });
  fs.writeFileSync(htmlPath, html, 'utf8');

  const offline = await context.newPage();
  await offline.setContent(html, { waitUntil: 'load' });
  await offline.evaluate(() => (document.fonts ? document.fonts.ready : undefined));
  await offline.waitForTimeout(300);
  const pngPath = path.join(root, pngRel);
  fs.mkdirSync(path.dirname(pngPath), { recursive: true });
  await offline.screenshot({ path: pngPath, fullPage: false });
  await browser.close();

  const report = {
    ok: true,
    page: pageId,
    scene: sceneId,
    url: baseUrl,
    entry: scene.entry || '',
    assertion,
    snapshot: htmlRel.split(path.sep).join('/'),
    png: pngRel.split(path.sep).join('/'),
    mocks: Object.keys(scene.cgi || {}),
    errors,
  };
  const reportPath = path.join(root, 'preview/run/render-scene-report.json');
  L.writeJson(reportPath, report);
  console.log(JSON.stringify(report));
}

main().catch((err) => {
  console.error(String(err && err.message ? err.message : err));
  process.exit(1);
});
