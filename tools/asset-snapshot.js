// A private replay snapshot for one marked pipeline invocation. The caller
// supplies a new directory per run and per source version, like API replays.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const v8 = require('node:v8');
const { createHash } = require('node:crypto');
const LIMIT = 64 * 1024 * 1024;
const allowed = new Set(['script', 'stylesheet', 'font']);

function eligible(origin, url, type, response) {
  if (!allowed.has(type) || response.status !== 200 || !Buffer.isBuffer(response.body)) return false;
  const parsed = new URL(url);
  if (parsed.origin !== origin || parsed.username || parsed.password ||
      [...parsed.searchParams.keys()].some(k => /token|auth|key|credential|signature|password/i.test(k))) return false;
  const h = response.headers;
  if (h['set-cookie'] || /private|no-store/i.test(h['cache-control'] || '') ||
      (h.vary || '').split(',').some(v => v.trim() && !/^(origin|accept-encoding)$/i.test(v.trim()))) return false;
  const mime = (h['content-type'] || '').split(';')[0].trim();
  return type === 'script' ? /^(application|text)\/(java|ecma)script$/i.test(mime) :
    type === 'stylesheet' ? /^text\/css$/i.test(mime) : /^(font\/|application\/font-)/i.test(mime);
}

function snapshot(directory, scope, origin) {
  const key = createHash('sha256').update('static-v1').update(origin).update(scope).digest('hex');
  const file = path.join(directory, 'assets-'+key);
  const entries = new Map();
  const stats = { loaded:0, added:0, bytes:0, hits:0 };
  function add(url, type, response) {
    if (entries.has(url) || !eligible(origin,url,type,response) || stats.bytes+response.body.length>LIMIT) return;
    entries.set(url,{type,response});
    stats.bytes += response.body.length;
    stats.added++;
  }
  try {
    if (fs.statSync(file).size <= LIMIT*2) {
      const data = v8.deserialize(fs.readFileSync(file));
      if (data.key === key) for (const [url, item] of data.entries) add(url,item.type,item.response);
    }
  } catch (e) {
    // A missing, incomplete or incompatible snapshot falls back to normal requests.
    entries.clear();
    stats.bytes = 0;
    if (e.code !== 'ENOENT') stats.invalid = true;
  }
  stats.loaded = entries.size;
  stats.added = 0;
  function get(url,type) {
    const item = entries.get(url);
    if (item && item.type===type) {
      stats.hits++;
      return item.response;
    }
  }
  function save() {
    if (!stats.added) return;
    const temp = file+'.'+process.pid+'.new';
    try {
      fs.writeFileSync(temp,v8.serialize({key,entries}),{mode:0o600,flag:'wx'});
      fs.renameSync(temp,file);
    } catch (e) {
      stats.writeError = e.code || 'snapshot write failure';
    }
  }
  return {add,get,save,stats};
}
module.exports = {snapshot};
