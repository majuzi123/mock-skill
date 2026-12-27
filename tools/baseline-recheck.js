'use strict';

const { createHash } = require('node:crypto');

// Keep the order of repeated responses for a single replay key. Independent
// endpoints may finish in any order. Only digests leave this observer.
function recording(isApi) {
  const requests = new Map();
  const entries = new Map();
  return {
    start(req) {
      if (!isApi(req)) return;
      // The replay lookup uses method and pathname, never the request
      // parameters. Compare all actual responses and keep origins isolated.
      requests.set(req, new URL(req.url()).origin);
    },
    response(req, reply) {
      const origin = requests.get(req);
      if (!origin) return;
      requests.delete(req);
      if (!entries.has(reply.key)) entries.set(reply.key, []);
      entries.get(reply.key).push([origin, reply.status, reply.contentType, reply.text]);
    },
    fingerprint({ fp, png, errors, finalUrl }) {
      if (requests.size || !entries.size || !fp?.tree || !png || errors.length) return null;
      const sorted = [...entries.keys()].sort().map(k => [k, entries.get(k)]);
      return createHash('sha256').update(JSON.stringify([sorted, finalUrl, fp.tree, fp.fullText,
        fp.toastsEver, fp.units])).digest('hex');
    },
  };
}

module.exports = { recording };
