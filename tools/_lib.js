'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

function writeJson(file, data) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(data, null, 2) + '\n', 'utf8');
}

function exists(file) {
  return fs.existsSync(file);
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

function listFiles(dir, filter) {
  const out = [];
  if (!fs.existsSync(dir)) return out;
  const walk = (current) => {
    for (const name of fs.readdirSync(current).sort()) {
      const full = path.join(current, name);
      const stat = fs.statSync(full);
      if (stat.isDirectory()) walk(full);
      else if (!filter || filter(full)) out.push(full);
    }
  };
  walk(dir);
  return out;
}

function canonical(obj) {
  return stableStringify(obj);
}

function stableStringify(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(stableStringify).join(',') + ']';
  return '{' + Object.keys(value).sort().map((k) => JSON.stringify(k) + ':' + stableStringify(value[k])).join(',') + '}';
}

function sha256(text) {
  return crypto.createHash('sha256').update(String(text), 'utf8').digest('hex');
}

function sha256File(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

function computePageKeys(pageIds) {
  const parsed = Array.from(new Set(pageIds)).sort().map((id) => ({
    id,
    parts: id.split('/').filter(Boolean),
  }));

  while (parsed.length && parsed.every((p) => p.parts.length > 1)
    && new Set(parsed.map((p) => p.parts[0])).size === 1) {
    parsed.forEach((p) => p.parts.shift());
  }

  parsed.forEach((p) => {
    if (p.parts.length >= 2 && p.parts[p.parts.length - 1] === p.parts[p.parts.length - 2]) p.parts.pop();
  });

  const generic = new Set(['index', 'page', 'view', 'main']);
  const depth = new Map(parsed.map((p) => [
    p.id,
    p.parts.length > 1 && generic.has(p.parts[p.parts.length - 1]) ? 2 : 1,
  ]));

  let changed = true;
  while (changed) {
    changed = false;
    const groups = new Map();
    for (const p of parsed) {
      const key = p.parts.slice(-depth.get(p.id)).join('-');
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(p);
    }
    for (const group of groups.values()) {
      if (group.length > 1) {
        for (const p of group) {
          if (depth.get(p.id) < p.parts.length) {
            depth.set(p.id, depth.get(p.id) + 1);
            changed = true;
          }
        }
      }
    }
  }

  const result = {};
  for (const p of parsed) {
    result[p.id] = p.parts.slice(-depth.get(p.id)).join('-').replace(/[^A-Za-z0-9._-]/g, '-');
  }
  return result;
}

function pngName(pageKey, sceneId, lang, defaultLang) {
  if (lang && defaultLang && lang !== defaultLang) return `i18n/${pageKey}--${sceneId}.png`;
  return `${pageKey}--${sceneId}.png`;
}

function htmlName(pageKey, sceneId, lang, defaultLang) {
  return pngName(pageKey, sceneId, lang, defaultLang).replace(/\.png$/, '.html');
}

function loadScope(root) {
  return readJson(path.join(root, 'preview/run/00-scope.json'));
}

function loadInventory(root) {
  const dir = path.join(root, 'preview/run/02-inventory');
  const names = ['routes', 'branches', 'clickmap', 'navgraph', 'fields', 'branch-eval'];
  const out = {};
  for (const name of names) {
    const file = path.join(dir, `${name}.json`);
    out[name] = fs.existsSync(file) ? readJson(file) : null;
  }
  return out;
}

function loadSpecs(root) {
  const base = path.join(root, 'preview/specs');
  const specs = new Map();
  for (const file of listFiles(base, (f) => f.endsWith('.json'))) {
    const spec = readJson(file);
    if (spec && spec.page) specs.set(spec.page, spec);
  }
  return specs;
}

function scenePng(scope, page, scene) {
  const pageKey = scope.pageKeys[page];
  return pngName(pageKey, scene.id, scene.lang, scope.defaultLang);
}

function sceneHtml(scope, page, scene) {
  const pageKey = scope.pageKeys[page];
  return htmlName(pageKey, scene.id, scene.lang, scope.defaultLang);
}

function isMainScene(scene) {
  return (scene.tier || 'main') === 'main';
}

function hasActions(scene) {
  return Array.isArray(scene.actions) && scene.actions.length > 0;
}

module.exports = {
  readJson, writeJson, exists, ensureDir, listFiles, canonical, stableStringify,
  sha256, sha256File, computePageKeys, pngName, htmlName, loadScope, loadInventory,
  loadSpecs, scenePng, sceneHtml, isMainScene, hasActions,
};
