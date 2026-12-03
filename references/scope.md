# S0 Scope

## What to ask

1. Which business scenario and boundary?
2. Frontend repo path, branch, commit.
3. Test site URL, login method, available permissions.
4. Run mode: `poc | review | fix | full | baseline | increment`.
5. Target device: PC, mobile, or both.
6. Whether real-site writes are allowed (default read-only).
7. Where issues and evidence images are submitted.
8. Delivery directory and developer working directory.

Discover from the workspace first; ask only what blocks the stage.

## `00-scope.json`

```json
{
  "projectRoot": "/abs/frontend",
  "device": "pc",
  "viewports": {"pc": {"width": 1440, "height": 900, "dpr": 1}},
  "pages": ["src/views/home"],
  "excluded": [{"page": "src/views/help", "reason": "out of this flow", "boundary": false}],
  "ownership": {"mount": "#app", "note": "header/footer injected by server"},
  "evidenceRoots": {"backend": "/abs/backend"},
  "version": "latest",
  "pageKeys": {"src/views/home": "home", "src/views/help": "help"},
  "defaultLang": "zh_CN",
  "diagrams": {"asked": false, "edge": false, "flow": false, "sitemap": false},
  "rescan": {
    "routes": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py routes",
    "branches": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py branches",
    "clickmap": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py clickmap",
    "navgraph": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py navgraph",
    "fields": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py fields",
    "branchEval": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py branch-eval"
  }
}
```

## Field rules

- `device`: `pc | mobile | both`, decided by meta viewport, real breakpoints, UA
  branches, mobile routes, and device-specific components. Never by the screenshot
  machine's screen width. If undecidable, stop and ask.
- `viewports`: positive integer width/height/dpr. Only include the sides being covered.
- `pages` + `excluded.page` must equal the full `routes.json` page set, with no overlap.
- `excluded` items need a non-empty `reason`; `boundary: true` only when the user
  explicitly declares the page belongs to another flow.
- `ownership.mount` and `ownership.note` must be non-empty.
- `pageKeys` covers every page, no collisions.
- `rescan` has all six commands, copied verbatim from each artifact's `scanner`.

## Page keys

Never use the bare filename. Algorithm (`scripts/_lib.py:compute_page_keys`):

1. Strip the common leading segments shared by all pages.
2. If the last two segments are equal, keep one.
3. Default depth 1.
4. If the last segment is `index|page|view|main`, depth starts at 2.
5. Group by current depth; on collision increase depth for each colliding page until unique.
6. Join with `-`, use only safe characters.

## Determinism

- Same input, two runs, byte-identical output.
- Arrays sorted by ID codepoint ascending (never `localeCompare`).
- No timestamps, absolute paths, random numbers, temp dir names.
- Same ID never changes between runs.
- Scanner command stored verbatim in `scanner`.
- Rescan commands stored in `00-scope.json.rescan` and re-run by final audit.
