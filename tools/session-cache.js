'use strict';

const path = require('node:path');
const fs = require('node:fs');
const {createHash} = require('node:crypto');

// Kept inside the driver's private, per-invocation and source-scoped directory.
function sessionPath(cacheDir, cfg, marked) {
  if (!cacheDir || !cfg.login) return;
  const key = JSON.stringify([cfg, !!marked, process.env.PW_CHANNEL]);
  return path.join(cacheDir, 'session-' + createHash('sha256').update(key).digest('hex'));
}

function readSession(file) {
  if (!file) return;
  try {
    const stat = fs.lstatSync(file);
    if (!stat.isFile() || (stat.mode & 0o077)) return;
    const saved = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (Array.isArray(saved.cookies) && Array.isArray(saved.origins) &&
        !saved.cookies.some(c => c.expires > 0 && c.expires <= Date.now() / 1000 + 60)) return saved;
  } catch {
    // A missing or incomplete login snapshot is a cache miss.
  }
}

module.exports = {sessionPath, readSession};
