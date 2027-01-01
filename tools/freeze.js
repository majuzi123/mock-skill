'use strict';

// 把浏览器里当前的页面冻结成一个自包含的静态 HTML：样式内联、图片转成 data URL、
// 表单里填的值写回属性、去掉脚本。render-scene.js（S6）和 explore.js 共用。

const DEFAULT_TIMEOUT_MS = 15000;

async function serialize(page, { timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) timeoutMs = DEFAULT_TIMEOUT_MS;
  let timer;
  const work = page.evaluate(async () => {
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

    // 页面里直接写在 <style> 标签中的样式（开发服务器通常这样注入）：其中引用的字体、背景图同样要内联，
    // 否则图标字体丢失，图标变成方块并把按钮撑宽。
    for (const el of document.querySelectorAll('style')) {
      let text = el.textContent || '';
      const urls = [...text.matchAll(/url\(\s*['"]?([^'")]+)['"]?\s*\)/g)].map((m) => m[1]);
      let changed = false;
      for (const raw of [...new Set(urls)]) {
        if (/^(data:|#|about:)/.test(raw)) continue;
        let abs; try { abs = new URL(raw, document.baseURI).href; } catch (err) { continue; }
        const data = await toData(abs);
        text = text.split(raw).join(data || 'about:blank');
        changed = true;
      }
      if (changed) el.textContent = text;
    }

    const images = {};
    for (const img of document.images) {
      const src = img.currentSrc || img.src;
      if (!src) continue;
      const data = src.startsWith('data:') ? src : await toData(src);
      images[src] = { data, w: img.naturalWidth || img.width || 1, h: img.naturalHeight || img.height || 1 };
      // 标签里写的可能是相对地址，和浏览器解析后的绝对地址不同：两个都登记，替换时才对得上
      const attr = img.getAttribute('src');
      if (attr && attr !== src) images[attr] = images[src];
    }

    for (const field of document.querySelectorAll('input, textarea, select')) {
      if (field.tagName === 'INPUT') {
        field.setAttribute('value', field.value ?? '');
        if (field.checked) field.setAttribute('checked', '');
        else field.removeAttribute('checked');
      } else if (field.tagName === 'TEXTAREA') {
        field.textContent = field.value ?? '';
      } else if (field.tagName === 'SELECT') {
        for (const option of field.options) {
          if (option.selected) option.setAttribute('selected', '');
          else option.removeAttribute('selected');
        }
      }
    }

    let html = document.documentElement.outerHTML;
    // outerHTML 不带文档类型声明；少了它浏览器按怪异模式排版（表格不继承字号等），页面会变样
    const doctype = document.doctype ? `<!DOCTYPE ${document.doctype.name}>` : '';
    return { html, sheets, images, doctype };
  });
  // The page may be running with a paused virtual clock. A timeout inside the
  // page then never fires, so the host must bound the whole snapshot operation.
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`freeze serialize timed out after ${timeoutMs} ms`)), timeoutMs);
  });
  try {
    return await Promise.race([work, timeout]);
  } finally {
    clearTimeout(timer);
  }
}

function snapshotIssues(html) {
  const issues = [];
  if (/<script\b/i.test(html)) issues.push('script');
  const attrs = /(?:src|href)\s*=\s*["']([^"']+)["']/gi;
  let match;
  while ((match = attrs.exec(html)) !== null) {
    const value = match[1].trim();
    if (/^(https?:)?\/\//i.test(value) || (value.startsWith('/') && !value.startsWith('//'))) {
      issues.push(`external:${value.slice(0, 60)}`);
    }
  }
  if (/url\(\s*['"]?(?:https?:)?\/\//i.test(html)) issues.push('css-url');
  if (/@import\s+(?:url\()?['"]?(?:https?:)?\/\//i.test(html)) issues.push('css-import');
  const ids = new Set();
  let idMatch;
  const idRe = /\bid\s*=\s*["']([^"']+)["']/gi;
  while ((idMatch = idRe.exec(html)) !== null) ids.add(idMatch[1]);
  const useRe = /<(?:use|image)\b[^>]*(?:href|xlink:href)\s*=\s*["']#([^"']+)["']/gi;
  while ((match = useRe.exec(html)) !== null) {
    if (!ids.has(match[1])) issues.push(`use-missing:${match[1]}`);
  }
  const imgRe = /<img\b[^>]*>/gi;
  while ((match = imgRe.exec(html)) !== null) {
    const tag = match[0];
    const w = /\bwidth\s*=\s*["']?(\d+(?:\.\d+)?)/i.exec(tag);
    const h = /\bheight\s*=\s*["']?(\d+(?:\.\d+)?)/i.exec(tag);
    if (!w || !h || Number(w[1]) <= 0 || Number(h[1]) <= 0) issues.push('img-size');
  }
  return issues;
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
  return (serialized.doctype ? serialized.doctype + '\n' : '') + html;
}

module.exports = { serialize, snapshotIssues, inlineHtml };
