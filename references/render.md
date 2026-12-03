# S6 Render, Snapshot, PNG

S6 performs four distinct checks that cannot substitute for each other:
run, state, assertion, offline.

## Order for one scene

1. Read `00-scope.json`, `01-env.json`, `specs/<page>.json`, `sources/<page>.json`.
2. Confirm device, viewport, DPR, mount point.
3. Start browser context.
4. Install entry-main-endpoint mock first, then retry/global-error endpoints, then
   dictionary/validation endpoints.
5. Open the real page URL with `entry`/query.
6. Inject `store`, `kv`, `vars`, `extraAttrs`.
7. Fix clock, locale, timezone; reduce animation.
8. Wait for fonts, main endpoint, stable page.
9. Execute spec actions.
10. Assert the state-unique feature.
11. Collect newly appearing validation hints and global messages.
12. Serialize DOM, styles, images, fonts, SVG sprites.
13. Run `normalize-snapshot`.
14. Reopen the snapshot at the fixed viewport, confirm mount is non-empty.
15. Run `shot.js` to produce PNG.
16. Write `assertions/<page>.json`.
17. Write `roundtrip/<page>.json` when field mapping exists.
18. On any failure delete that scene's PNG and HTML; never write `ok: true`.

The "real page URL" is the local dev server or local production build, never the test or
production site. Live sites are read-only calibration and reproduction only.

## Mock priority

1. Project mock switch / test data entry (most stable).
2. Browser request interception (most common).
3. Page state injection (store/kv/startup params).
4. Contract fixtures generated from OpenAPI.
5. Temporary source instrumentation (local only, must be revertible).

Never modify business source for one scene. Never replace real components with fake DOM.

## Interception order

Entry main endpoint -> retry/global-error endpoints -> dictionary/enum/permission/config
-> validation/async-check/detail endpoints. Match on path, method, query, key request
fields, and call order/count.

```json
{"endpoint": "GetOrderList", "method": "POST",
 "match": {"path": "/api/order/list"}, "status": 200,
 "body": {"code": 0, "data": {"total": 0, "items": []}},
 "delayMs": 0, "headers": {"content-type": "application/json"}}
```

## Actions

Wait for visible/clickable before clicking. Fire `input` and `change` after filling. Use
typing when a component rejects `fill`. Hover before serializing hover-only layers. For
pure CSS `:hover`, write computed styles back to the element. Blur for blur-triggered
validation. For transparent file inputs, disable pointer events before freezing styles.
Overlays attached to `body` use `shotViewport` and scroll the control above center.

Equivalent constructions record `realPath`, `reasonNotFollowed`, `sameStateAs`.

## Serialization

Self-contained HTML:
- inline all CSS;
- images inline or data URLs;
- inline only the font shards this page requested; keep unused `@font-face` fallbacks;
- resolve relative URLs to absolute before fetching;
- no `http`, protocol-relative, or site-relative URLs left;
- remove `script`;
- write form `value`/`checked`/`selected` back to HTML attributes;
- every `img` gets pixel width/height;
- keep SVG sprites with `<use>`;
- when the component library appends sprites to `body`, copy the whole sprite or used symbols;
- every `<use>` must resolve to an `id` in the same file;
- keep classes the page adds to `body`; note external public CSS in `ownership.note`.

## Normalization

Before PNG: resolve framework layout nodes hoisted to `body` using layout data scope; fix
`<li>`/`<tr>` placed inside plain `<div>`; restore hoisted header operations; remove
favicon; rewrite external `href` to an offline placeholder; add explicit image dimensions.
On rerun `moved`, `lists`, `header`, `images` must be 0 and stable. Record gaps; never crop
to hide a blank screen.

## PNG

`render.js` only opens an existing snapshot and screenshots at the scoped viewport. It
does not construct pages or execute actions.

Checks: snapshot exists; viewport matches device; width/height/dpr positive; mount
non-empty; no fallback to Songti; no zero-width images; no uncaught exceptions; layout
stable before/after.

Files:
- `preview/pages/<pageKey>--<sceneId>.png`
- non-default locale: `preview/pages/i18n/<pageKey>--<sceneId>.png`
- snapshot same name, `.html`.

## Stop conditions

Delete the scene's PNG and HTML, and never mark `ok: true`, when: text has no `from`;
unique feature absent; actual font is Songti; `script` remains; non-inlined resource
remains; `<use>` unresolved; icon has no size; undeclared viewport; uncaught exception;
image/font/style load failure; empty mount.
