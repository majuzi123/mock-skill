'use strict';

// Run before importing Playwright, including when a browser tool is run directly.
// Bootstrapped copies live in preview/tmp or preview/tmp/tools.
const fs = require('node:fs');
const path = require('node:path');
const base = path.basename(__dirname) === 'tools' ? path.dirname(__dirname) : __dirname;
const dir = path.basename(base) === 'tmp' ? base : path.resolve(base, '../tmp');
fs.mkdirSync(dir, {recursive: true, mode: 0o700});
if (!fs.lstatSync(dir).isDirectory()) throw new Error(`Expected a local temporary directory at ${dir}`);
for (const key of ['TMPDIR', 'TMP', 'TEMP']) process.env[key] = dir;
