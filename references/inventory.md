# S2 Source Inventory

## Scanner contract

Every scanner (Python, Node, TS API, Babel) must:
- read `JSON_OUT` and write structured JSON there; without it, print a human summary;
- include a top-level `scanner` field with the verbatim command;
- never read or write `00-scope.json`;
- never write timestamps, absolute paths, random values;
- produce byte-identical output on rerun;
- sort arrays by ID codepoint;
- leave undecidable facts as `unrecognized`/unresolved rather than guessing.

Inventory agents report only facts present in code. They do not decide what to screenshot.

## `routes.json`

```json
{"scanner": "node preview/tmp/routes.js",
 "routes": [{"id": "src/router/index.ts:12:src/views/home",
             "page": "src/views/home", "route": "/home",
             "evidence": "src/router/index.ts:12"}]}
```

- Page IDs are the shared unit for specs, scope, and edges.
- Multiple URLs on one view are one page.
- Resolve dynamic imports, aliases, `@/views`.
- Server-rendered URLs absent from this repo are not pages.
- Only fall back to `src/pages/*.vue` when the router is empty.

## `branches.json`

Must cover `v-if`, `v-else-if`, `v-else`, `v-show`, JSX `&&`, ternaries, conditional
render functions, list-item switches, component-internal conditions, device/breakpoint
conditions, backend-field conditions, user dimensions (allowlist, gray release,
permission, identity), entry params, async validation, locale, error codes, legacy shapes.

```json
{"scanner": "node preview/tmp/branches.js",
 "branches": [{"id": "src/views/home.vue:12:item.show",
               "page": "src/views/home", "file": "src/views/home.vue",
               "line": 12, "expr": "item.show"}]}
```

ID format `<file>:<line>:<expr>` with trimmed expression. `else` gets its own row with an
empty expression. IDs are immutable once emitted.

## `clickmap.json`

Allowed `kind`: `route | external | overlay | native | data-onClick | custom-event |
unrecognized | noop`.

```json
{"scanner": "node preview/tmp/clickmap.js",
 "items": [{"id": "src/views/home.vue:40:onHelp", "page": "src/views/home",
            "kind": "external", "handler": "onHelp", "label": "帮助",
            "file": "src/views/home.vue", "line": 40,
            "effects": ["打开帮助中心"], "targets": ["https://help.example"]}]}
```

- Follow addresses to constants/interface fields before declaring external.
- Unresolvable target is `unrecognized`, never a guess.
- Overlay controls (dropdown, date, upload, autocomplete, tooltip) each need at least
  one row unless the page has none.
- File pickers are `native`, not `overlay`.
- A close-only action may be its own row.

## `navgraph.json`

```json
{"scanner": "node preview/tmp/navgraph.js",
 "edges": [{"id": "src/views/home->src/views/detail?tab=all",
            "from": "src/views/home", "to": "src/views/detail",
            "query": "tab=all", "evidence": ["src/views/home.vue:88"]}]}
```

Must cover: target in a variable (collect file-level `pages/x/y` literals first),
non-router navigation (`location`, `window.open`, host-open), helper call closure,
logic in shared modules attributed via imports, and brace-balanced function bodies
(skip braces in params/return types). Wizard next steps and tab/query changes are edges.
External targets stay in `clickmap`, not here.

## `fields.json`

Only fields the page code actually reads.

```json
{"scanner": "node preview/tmp/fields.js",
 "fields": [{"id": "GetHomeResp.couponList", "page": "src/views/home",
             "referenced": true, "source": "api:GetHomeResp.couponList",
             "evidence": ["src/views/home.vue:56"]}]}
```

- Use return-type annotations; otherwise map interface names to response messages.
- Never full-text match contract field names (`key`, `model` cause false positives).
- Existence-only checks (`v-if`) still count because they affect state.

## `branch-eval.json`

Runs after all specs exist, using each page's scene data (`entry`, `vars`,
`extraAttrs`, `cgi`, `store`, `kv`).

```json
{"scanner": "node preview/tmp/branch-eval.js",
 "results": [{"id": "src/views/home.vue:12:item.show", "status": "flipped"}]}
```

Statuses: `flipped`, `always-true`, `always-false`, `unverified`. Must cover exactly
the branch IDs in `branches.json`. `always-true`/`always-false` describe the current
scene set only, not global unreachability.

## Starter vs project scanners

`preview_scanner.py` is a starter: simple routes, `v-if`/`v-else-if`/`v-show`,
`@click`/`href`. It returns empty `navgraph` and `fields`. `npm run`/`python3`
commands go into both the artifact `scanner` field and `00-scope.json.rescan`.

## Gates

- five JSON files exist, each with non-empty `scanner`;
- `routes.page` equals `pages` + `excluded`;
- IDs unique inside a file;
- `navgraph.from/to` are known pages;
- `branch-eval` covers all branches;
- rerun output matches the on-disk JSON.
