# S3 Page Specs and S3b Branch Evaluation

One file per page: `preview/specs/<page>.json`. The spec agent classifies inventory IDs
into three buckets: rendered (`covers`), unreachable (`blocked` + legal reason), or
missing data (`blocked` + `missing-data` + field ID).

The spec agent writes no CSS, invents no copy, and takes no screenshots.

## Full example

```json
{
  "page": "src/views/home",
  "mapping": false,
  "estimate": {"expected": {"main": 3, "edge": 1}, "axis": "business type",
               "coverage": "boundary", "dense": false, "risk": ""},
  "scenarios": [
    {"id": "正常态", "name": "正常态", "tier": "main", "device": "pc",
     "entry": "tab=all", "vars": {"merchantName": "示例商户"}, "extraAttrs": {},
     "cgi": {"GetHome": {"code": 0, "data": {"couponList": [{"id": 1, "name": "示例券"}]}}},
     "store": {}, "kv": {},
     "covers": ["src/views/home.vue:12:item.show"],
     "actions": [], "feeds": ["GetHomeResp.couponList"]},
    {"id": "空列表", "name": "空列表", "tier": "main", "device": "pc",
     "cgi": {"GetHome": {"code": 0, "data": {"couponList": []}}},
     "covers": ["src/views/home.vue:20:couponList.length"],
     "actions": [], "feeds": ["GetHomeResp.couponList"]},
    {"id": "排序展开", "name": "排序展开", "tier": "main", "device": "pc",
     "covers": ["src/views/home.vue:30:sortOpen"],
     "actions": [{"click": ".sort-btn"}], "feeds": []}
  ],
  "exits": [{"id": "src/views/home.vue:40:onHelp", "label": "帮助",
             "to": "https://help.example", "from": "src/views/home.vue:44"}],
  "resolved": [], "blocked": [], "sections": []
}
```

## Splitting scenes

Display axes, in order: device, backend fields, business object type, object state,
user dimension, async result, version. Split only for visible differences.

Merge: identical pictures, enum values sharing copy, toast-only transient, cursor blink.
Never merge: empty vs data, default vs failure, permitted vs forbidden, dialog open vs
closed, different business types with different layout/fields, same error template with
different code copy.

## `tier`

- `main`: full skeleton, named state of the primary object, empty/full/overflow/badge,
  one representative per overlay control, one per distinct hover/focus/pressed style,
  validation (empty submit + one per format), error pages when the page's job is errors.
- `edge`: whole-page failure, multi-block failure, rare error codes, legacy/identity-only
  blocks, other languages, spinner-only first paint, overlong copy, cross-field validation.
- `lang`, `legacy`, and copy-free `transient` are always `edge`.

## Scene data

- `entry`: query string; at least one scene must match every inbound edge query.
- `vars`: semantic page data (use semantic names, not internal IDs).
- `extraAttrs`: backend fields that only flow downward.
- `cgi`: patches over project mocks, keyed by endpoint. Fields must exist in the contract.
- `store`: only the keys this scene needs.
- `kv`: client cache keys for login/preferences/feature flags.
- `now`: optional ISO time; default fixed value otherwise.
- `shotViewport`: true when an overlay is attached to `body`.

## Actions

Empty `actions` means the scene renders from entry data alone. Allowed keys:
`click`, `text`, `fill`+`value`, `type`+`value`, `hover`, `blur`, `eval`, `wait`.

Locator priority: stable test id, accessible name, stable CSS, visible text. Avoid
`nth-child` unless no stable anchor exists, and document why.

`eval` is an equivalent construction. It must record `realPath`, `reasonNotFollowed`,
and `sameStateAs`.

## Assertions

Every scene with actions needs an assertion with `ok: true`, proving a feature unique to
that state: button copy change, state-only block, read-only field, dialog root, empty
list, error hint, selected tab. Never assert "page still exists".

```json
{"page": "src/views/home",
 "scenes": [{"id": "空列表", "ok": true,
             "evidence": "列表区域显示空态插画和「暂无数据」，加载态已消失"}]}
```

## exits / resolved / blocked

- `exits`: one per `external` click; `to` from a constant or field name; `from` is file:line.
- `resolved`: closes `unrecognized` clicks; verdict in `route | external | overlay | native |
  noop | data-onClick | custom-event`; evidence must be a real file:line.
- `blocked`: has `branchId` or `fieldId`, `reason`, `evidence`. Reasons: `native-ui`,
  `dead-branch`, `needs-runtime-measure`, `missing-data`, `version-only`.

Branches that evaluate `always-true`/`always-false` still need a blocked explanation for
the missing opposite form.

## Estimate

`expected.main`, `expected.edge`, `axis`, `coverage` (`full | boundary | pairwise`),
`dense`, `risk`. `coverage: boundary` is combination coverage, not tier `edge`.

## Locale / legacy / transient

Other locales get `--en` IDs, `lang`, `tier: edge`. With `both`, device suffix is last:
`正常态--en--pc`. Hard-coded copy or backend-localized copy gets no locale scenes.
Legacy scenes set `legacy: true`, `tier: edge`. Gray-release switches go to `blocked`.
Transient states may set `transient: true` when they still deserve a screenshot.

## S3b

Branch evaluation reads specs and templates, never modifies them. `always-true` /
`always-false` are statements about the current scene set, not global unreachability.
Unsupported expressions become `unverified`, never a guess. Re-run after any spec change.
