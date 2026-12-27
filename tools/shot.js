#!/usr/bin/env node
'use strict';

require('./project-temp');

const fs = require('fs');
const http = require('http');
const path = require('path');

function loadPlaywright() {
  for (const name of ['playwright', 'playwright-core']) {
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

const MIME = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.svg': 'image/svg+xml', '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.json': 'application/json' };

function serve(dir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent(req.url.split('?')[0]);
      const file = path.join(dir, urlPath === '/' ? 'index.html' : urlPath);
      if (!file.startsWith(dir) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
        res.statusCode = 404;
        res.end('not found');
        return;
      }
      res.setHeader('content-type', MIME[path.extname(file)] || 'application/octet-stream');
      fs.createReadStream(file).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const snapshot = args.snapshot && path.resolve(args.snapshot);
  const out = args.out && path.resolve(args.out);
  const mount = args.mount || '#app';
  const viewport = parseViewport(args.viewport);
  if (!snapshot || !out) {
    console.error('usage: shot.js --snapshot <html> --out <png> [--viewport 1440x900@1] [--mount #app]');
    process.exit(2);
  }
  if (!fs.existsSync(snapshot)) {
    process.stdout.write(JSON.stringify({ ok: false, reason: 'snapshot-missing' }) + '\n');
    process.exit(1);
  }
  const pw = loadPlaywright();
  if (!pw) {
    process.stdout.write(JSON.stringify({ ok: false, reason: 'playwright-not-installed' }) + '\n');
    process.exit(3);
  }

  const server = await serve(path.dirname(snapshot));
  const port = server.address().port;
  const browser = await pw.chromium.launch({ headless: true });
  const errors = [];
  const failed = [];
  try {
    const context = await browser.newContext({ viewport, locale: 'zh-CN', timezoneId: 'Asia/Shanghai', reducedMotion: 'reduce' });
    const page = await context.newPage();
    page.on('pageerror', (err) => errors.push(String(err)));
    page.on('requestfailed', (req) => failed.push(`${req.url()} ${req.failure()?.errorText || ''}`));
    page.on('response', (res) => { if (res.status() >= 400) failed.push(`${res.url()} ${res.status()}`); });

    await page.goto(`http://127.0.0.1:${port}/${encodeURIComponent(path.basename(snapshot))}`,
      { waitUntil: 'networkidle', timeout: 30000 });
    await page.evaluate(() => (document.fonts ? document.fonts.ready : undefined));
    await page.waitForTimeout(300);

    const mountInfo = await page.evaluate((sel) => {
      const el = document.querySelector(sel);
      return { found: Boolean(el), children: el ? el.childElementCount : 0 };
    }, mount);

    const imageInfo = await page.evaluate(() => Array.from(document.images)
      .map((img) => ({ src: img.currentSrc || img.src, naturalWidth: img.naturalWidth, width: img.width })));
    const zeroWidth = imageInfo.filter((img) => img.naturalWidth === 0);

    const layout1 = await page.evaluate(() => ({ w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight }));
    await page.waitForTimeout(200);
    const layout2 = await page.evaluate(() => ({ w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight }));

    let fonts = [];
    try {
      const client = await context.newCDPSession(page);
      await client.send('DOM.enable');
      await client.send('CSS.enable');
      const { root } = await client.send('DOM.getDocument');
      const { nodeId } = await client.send('DOM.querySelector', { nodeId: root.nodeId, selector: 'body' });
      if (nodeId) {
        const res = await client.send('CSS.getPlatformFontsForNode', { nodeId });
        fonts = Array.from(new Set(res.fonts.map((f) => f.familyName)));
      }
    } catch (err) { /* font probe is advisory here; gate enforces samples */ }

    if (mountInfo.found && mountInfo.children > 0 && zeroWidth.length === 0 && errors.length === 0 && failed.length === 0
      && layout1.w === layout2.w && layout1.h === layout2.h) {
      fs.mkdirSync(path.dirname(out), { recursive: true });
      await page.screenshot({ path: out, fullPage: false });
      process.stdout.write(JSON.stringify({ ok: true, fonts, mount: mountInfo, images: imageInfo.length }) + '\n');
    } else {
      process.stdout.write(JSON.stringify({
        ok: false,
        reason: 'snapshot-check-failed',
        mount: mountInfo,
        zeroWidth: zeroWidth.length,
        errors,
        failed: failed.slice(0, 10),
        layoutStable: layout1.w === layout2.w && layout1.h === layout2.h,
      }) + '\n');
      process.exitCode = 1;
    }
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((err) => {
  process.stdout.write(JSON.stringify({ ok: false, reason: String(err.message || err).slice(0, 500) }) + '\n');
  process.exit(1);
});
