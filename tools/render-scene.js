#!/usr/bin/env node
'use strict';

require('./project-temp');

const fs = require('fs');
const path = require('path');
const L = require('./_lib');
const { normalize } = require('./normalize-snapshot');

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

function loadSource(root, pageId, sceneId) {
  const file = path.join(root, 'preview/run/sources', `${pageId}.json`);
  if (!fs.existsSync(file)) return { exists: false, texts: [] };
  const data = L.readJson(file);
  const entry = (data.scenes || []).find((item) => (item.sceneId || item.scene) === sceneId);
  return { exists: true, entry, texts: entry ? (entry.texts || []) : [] };
}

function checkSourceTexts(source, bodyText) {
  const compact = (value) => String(value || '').replace(/\s+/g, ' ').trim();
  const haystack = compact(bodyText);
  const missing = (source.texts || [])
    .filter((item) => item && item.text)
    .filter((item) => !haystack.includes(compact(item.text)))
    .map((item) => item.text);
  const noFrom = (source.texts || []).filter((item) => !String(item.from || '').trim()).map((item) => item.text || '?');
  return { missing, noFrom };
}

function writeAssertion(root, pageId, sceneId, assertion) {
  const file = path.join(root, 'preview/run/assertions', `${pageId}.json`);
  let data = { page: pageId, scenes: [] };
  if (fs.existsSync(file)) {
    try { data = L.readJson(file); } catch (err) { data = { page: pageId, scenes: [] }; }
  }
  data.page = pageId;
  data.scenes = (data.scenes || []).filter((item) => (item.id ?? item.scene) !== sceneId);
  data.scenes.push({
    id: sceneId,
    ok: Boolean(assertion.ok),
    evidence: assertion.evidence || assertion.detail || '',
  });
  data.scenes.sort((a, b) => String(a.id).localeCompare(String(b.id)));
  L.writeJson(file, data);
}

function patchFor(scene, name, map, root) {
  const raw = (scene.cgi || {})[name];
  if (!raw) return null;
  const base = map[name] || {};
  const pathPattern = raw.path || base.path || (name.startsWith('/') ? name : null);
  if (!pathPattern) return null;
  let body = raw.body !== undefined ? raw.body : (raw.data !== undefined ? { code: 0, data: raw.data } : raw);
  const fixture = raw.fixture || base.fixture;
  if (fixture) {
    const file = path.join(root, fixture);
    if (!fs.existsSync(file)) throw new Error(`mock 夹具不存在: ${fixture}`);
    body = L.readJson(file);
  }
  return {
    pattern: `**${pathPattern}`,
    method: raw.method || base.method || 'GET',
    status: raw.status || base.status || 200,
    headers: { 'content-type': 'application/json', ...(base.headers || {}), ...(raw.headers || {}) },
    body,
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

const { serialize, snapshotIssues, inlineHtml } = require('./freeze');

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
    const patch = patchFor(scene, name, map, root);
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
    window.__H5_PROMPTS__ = [];
    for (const [key, value] of Object.entries(data.kv || {})) {
      localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
    }
    const selectors = '[role="alert"], .error, .invalid, .ant-form-item-explain, [class*="toast"], [class*="message"], [class*="error"], [class*="invalid"], [aria-invalid="true"]';
    const record = (node) => {
      if (!(node instanceof Element)) return;
      const targets = [];
      if (node.matches(selectors)) targets.push(node);
      node.querySelectorAll(selectors).forEach((item) => targets.push(item));
      for (const target of targets) {
        const text = (target.innerText || target.textContent || '').replace(/\s+/g, ' ').trim();
        if (!text || text.length > 200) continue;
        if (window.__H5_PROMPTS__.some((item) => item.text === text)) continue;
        window.__H5_PROMPTS__.push({ text, tag: target.tagName.toLowerCase(), cls: String(target.className || '').slice(0, 80) });
      }
    };
    document.addEventListener('DOMContentLoaded', () => {
      const root = document.body || document.documentElement;
      new MutationObserver((mutations) => {
        for (const mutation of mutations) {
          mutation.addedNodes.forEach(record);
          if (mutation.type === 'characterData') record(mutation.target.parentElement);
        }
      }).observe(root, { subtree: true, childList: true, characterData: true });
    });
  }, { vars: scene.vars || {}, store: scene.store || {}, kv: scene.kv || {}, extraAttrs: scene.extraAttrs || {} });

  let target = baseUrl;
  if (scene.entry) target += (target.includes('?') ? '&' : '?') + scene.entry;
  await page.goto(target, { waitUntil: scene.waitUntil || 'networkidle', timeout: 45000 });
  await page.evaluate(() => (document.fonts ? document.fonts.ready : undefined));
  await page.waitForTimeout(Number(scene.settleMs || 400));

  await act(page, scene.actions);
  const assertion = await assertScene(scene, page);
  const prompts = await page.evaluate(() => (window.__H5_PROMPTS__ || []).slice(0, 50));

  const cleanup = () => {
    for (const rel of [htmlRel, pngRel]) {
      const file = path.join(root, rel);
      try { if (fs.existsSync(file)) fs.unlinkSync(file); } catch (err) { /* 忽略清理失败 */ }
    }
  };

  const fail = async (message, extra) => {
    cleanup();
    await browser.close();
    L.writeJson(path.join(root, 'preview/run/render-scene-report.json'), {
      ok: false, page: pageId, scene: sceneId, assertion, errors, ...(extra || {}),
    });
    console.error(message);
    process.exit(1);
  };

  if (!assertion.ok) await fail(`断言失败: ${assertion.detail}`);
  if (errors.length) await fail(`页面异常: ${errors.join('; ')}`);

  const bodyText = await page.evaluate(() => document.body.innerText || '');
  const source = loadSource(root, pageId, sceneId);
  const requireSource = L.isMainScene(scene) && !args['allow-missing-sources'];
  let sourceCheck = { required: requireSource, exists: source.exists, missing: [], noFrom: [] };
  if (requireSource) {
    if (!source.exists || !source.entry || !source.texts.length) {
      await fail(`缺少溯源: ${pageId} / ${sceneId}`);
    }
    sourceCheck = { ...sourceCheck, ...checkSourceTexts(source, bodyText) };
    if (sourceCheck.noFrom.length) await fail(`文案缺少 from: ${sourceCheck.noFrom.join(', ')}`);
    if (sourceCheck.missing.length) await fail(`界面文字没有溯源: ${sourceCheck.missing.join(', ')}`);
  }

  const serialized = await serialize(page);
  const rawHtml = inlineHtml(serialized);
  const normalized = normalize(rawHtml);
  const second = normalize(normalized.html);
  const structural = normalized.stats.moved + normalized.stats.lists + normalized.stats.header;
  if (structural > 0) {
    await fail(`快照规范化仍有未修复结构: ${JSON.stringify(normalized.stats)}`);
  }
  if (second.html !== normalized.html) {
    await fail('快照规范化不稳定：第二次输出与第一次不同');
  }
  const html = normalized.html;
  const snapshotProblems = snapshotIssues(html);
  if (snapshotProblems.length) {
    await fail(`快照自检失败: ${snapshotProblems.slice(0, 10).join(', ')}`);
  }
  const htmlPath = path.join(root, htmlRel);
  fs.mkdirSync(path.dirname(htmlPath), { recursive: true });
  fs.writeFileSync(htmlPath, html, 'utf8');

  let assertionPath = '';
  if (L.hasActions(scene)) {
    writeAssertion(root, pageId, sceneId, {
      ok: true,
      detail: assertion.detail,
      evidence: scene.assert?.evidence || assertion.detail,
    });
    assertionPath = `preview/run/assertions/${pageId}.json`;
  }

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
    sourceCheck,
    prompts,
    normalize: normalized.stats,
    normalizeRerun: second.stats,
    assertionFile: assertionPath,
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
