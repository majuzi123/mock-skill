#!/usr/bin/env node
'use strict';

require('./project-temp');

const fs = require('fs');
const path = require('path');

function loadPlaywright() {
  for (const name of ['playwright', 'playwright-core']) {
    try {
      return require(name);
    } catch (err) { /* try next */ }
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
      if (next && !next.startsWith('--')) { out[key] = next; i += 1; }
      else out[key] = true;
    }
  }
  return out;
}

function parseViewport(text) {
  const [size, dpr] = String(text || '1440x900@1').split('@');
  const [w, h] = size.split('x').map(Number);
  return { width: w, height: h, deviceScaleFactor: Number(dpr || 1) };
}

async function probe(url, viewport) {
  const pw = loadPlaywright();
  if (!pw) {
    return { ok: false, reason: 'playwright-not-installed', samples: [] };
  }
  const browser = await pw.chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ viewport, locale: 'zh-CN', timezoneId: 'Asia/Shanghai' });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (err) => errors.push(String(err)));
    await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 });
    await page.evaluate(() => (document.fonts ? document.fonts.ready : undefined));

    let samples = [];
    try {
      const client = await context.newCDPSession(page);
      await client.send('DOM.enable');
      await client.send('CSS.enable');
      const { root } = await client.send('DOM.getDocument');
      const { nodeId } = await client.send('DOM.querySelector', { nodeId: root.nodeId, selector: 'body' });
      if (nodeId) {
        const { fonts } = await client.send('CSS.getPlatformFontsForNode', { nodeId });
        const families = Array.from(new Set(fonts.map((f) => f.familyName)));
        samples = [{ selector: 'body', fonts: families, source: 'cdp-platform-fonts' }];
      }
    } catch (err) {
      samples = [{ selector: 'body', fonts: [], source: 'cdp-error', error: String(err).slice(0, 200) }];
    }
    if (!samples.some((sample) => (sample.fonts || []).length > 0)) {
      // 部分无头 Chromium 版本不返回 platform fonts；退回实际 computed font-family。
      const families = await page.evaluate(() => {
        const nodes = [document.body, ...document.querySelectorAll('h1,h2,h3,p,button,td,th,span')].slice(0, 30);
        const out = new Set();
        for (const node of nodes) {
          if (!node) continue;
          const value = getComputedStyle(node).fontFamily || '';
          for (const part of value.split(',')) {
            const name = part.trim().replace(/^["']|["']$/g, '');
            if (name) out.add(name);
          }
        }
        return Array.from(out);
      });
      if (families.length) samples = [{ selector: 'body', fonts: families, source: 'computed-font-family' }];
    }

    const mountInfo = await page.evaluate(() => {
      const mount = document.querySelector('#app, #root, [data-app]');
      return { mountFound: Boolean(mount), mountChildren: mount ? mount.childElementCount : 0, title: document.title };
    });

    return {
      ok: errors.length === 0 && mountInfo.mountFound && mountInfo.mountChildren > 0,
      playwright: true,
      errors,
      samples,
      mount: mountInfo,
    };
  } finally {
    await browser.close();
  }
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.probe) {
    console.error('usage: browser.js --probe <url> [--viewport 1440x900@1]');
    process.exit(2);
  }
  let result;
  try {
    result = await probe(args.probe, parseViewport(args.viewport));
  } catch (err) {
    result = { ok: false, reason: String(err.message || err).slice(0, 500), samples: [] };
  }
  process.stdout.write(JSON.stringify(result) + '\n');
  process.exit(result.ok ? 0 : 1);
}

main();
