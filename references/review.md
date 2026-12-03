# S8 Review: screenshots, interactions, source

## Required inputs

`preview/pages/`, `02-inventory/navgraph.json`, `02-inventory/clickmap.json`,
`preview/run/assertions/`, `preview/run/sitemap-nodes.json`, scene knowledge base,
read-only live entry. Without these, no "find problems by looking at pictures" mode.

## Bundle build order

1. Read navgraph, clickmap, sitemap, goals.
2. Derive page set from navgraph and sitemap.
3. Attach PNGs by page ID and `pageAliases`.
4. Attach assertions by scene ID.
5. Build nodes, edges, actions.
6. Emit structural candidates: missing screenshot, failure without recovery, external
   jump losing context, strong action without feedback.
7. Emit UX rule table.
8. Map user goals to pages.
9. Emit three transition types (visual state, source navigation, unmatched).
10. Emit transition packets.
11. Emit evidence cards, journeys, coverage.
12. Emit `interaction-path-review.html`.
13. Emit `review-report.html`.

## Page set

Prefer explicit pages in navgraph. Otherwise merge sitemap node IDs, navgraph `from`,
navgraph `to`. Deduplicate with stable order; never drop all screenshots because one
file lacks a page list.

## Screenshot indexing

`<pageKey>--<sceneId>.png`. Generate possible page keys, add `pageAliases`, match by
`<pageKey>--`. On multiple prefix groups pick the largest. Unmatched PNGs go to
`unmatched-visual-state`, never silently dropped.

## Assertion indexing

```json
{"page": "src/views/home",
 "scenes": [{"scene": "空列表", "evidence": "...", "ok": true}]}
```

Match by scene. Missing assertion makes the screenshot a candidate only.

## Nodes / edges / actions

Node: id, title, screenshots[{file,label}], assertions, jumpNote, returnNote, outgoing.
Edge: id, from, to, query, evidence, samePage.
Action: id, page, kind, label, event, source, effects, targets.

Every node must answer: which state screenshots, which inbound/outbound edges, which
controls, each action's source location, which assertions prove the state.

## Scene knowledge base

```json
{"schemaVersion": 1, "scenario": {"name": "订单管理"},
 "goals": [{"goalId": "G1", "name": "查看失败明细", "description": "...",
            "actor": "运营人员", "preconditions": ["已登录"],
            "actorSteps": ["打开订单列表"], "expectedOutputs": ["看到失败原因"],
            "keywords": ["失败", "明细"], "pageHints": ["src/views/order/list"],
            "source": "docs/order-goal.md:12"}]}
```

`schemaVersion` must be 1; goals non-empty; every goal has id and name; `pageHints`
take priority; keyword matching is candidate only; no UI evidence -> `no-ui-evidence`.

## Goal mapping

Explicit page hint exists -> `mapped`, evidence `explicit-hint`. Otherwise keyword match
page title, page ID, scene name; title weighs more than scene; threshold then top 8;
none -> `no-ui-evidence`. Confidence is `knowledge-provided` or `candidate`.

## Three transition types

1. Baseline visual state: one per page, priority 正常态 > 默认态 > 初始 > 列表 > 空列表 >
   first. Reviewed alone, marked `visual-state`.
2. Visual state change: baseline vs another state; `assertion-backed` or `candidate`.
3. Source navigation: one per navgraph edge, `source-proven`; note that the first target
   screenshot is not proof of the exact post-action state.
4. Unmatched screenshots are still reviewed; page attribution is an evidence gap.

## 20 UX rules

| Rule | Name | Question |
|---|---|---|
| UX-01 | Task and context | Does the user know where they are, why, and what's next? |
| UX-02 | Discoverability | Are primary/secondary actions and entries visible and understandable? |
| UX-03 | Visual hierarchy | Are title, primary action, key info, and secondary info ordered correctly? |
| UX-04 | Visual language | Are color, type, weight, icons, control shapes and states consistent? |
| UX-05 | Layout and spacing | Grouping, alignment, whitespace, density, dialog size reasonable? |
| UX-06 | Size and overflow | Truncation, overlap, edge collision, scroll traps, narrow-screen failure? |
| UX-07 | Navigation and location | Breadcrumb, back, tabs, cross-page jumps predictable? |
| UX-08 | Copy and terminology | Titles, buttons, hints, errors clear and consistent? |
| UX-09 | Data relevance | Is the data sufficient for the current decision? |
| UX-10 | Data readability | Headers, numbers, units, empty/zero, status, time, long text? |
| UX-11 | Input and selection | Labels, defaults, required, constraints, validation timing, echo? |
| UX-12 | Action feedback | Loading, disabled, success, failure, double-submit prevention? |
| UX-13 | Recovery and tolerance | Failure, cancel, back usable? Work preserved? |
| UX-14 | State and context | Filters, pagination, selection, version, environment, expansion preserved? |
| UX-15 | Consistency | Same object/state/action/return behaves consistently? |
| UX-16 | Accessibility | Color not the only cue, contrast, focus, keyboard, naming, hit area? |
| UX-17 | Risk and confirmation | Delete/stop/rerun/batch/external jump confirmed with scope? |
| UX-18 | Efficiency | Too many steps, repeated entry, missing defaults? |
| UX-19 | Trust and traceability | Update time, data source, operator, task identity, async progress? |
| UX-20 | Boundary states | Default, empty, loading, disabled, partial success, failure, no permission, timeout? |

Internal tools treat accessibility as advisory by default; do not auto-block on pure
keyboard or naming issues.

## Transition packet

```json
{"schemaVersion": 1, "transitionId": "TR-0037", "reviewPriority": "interaction-first",
 "goalContext": [], "transition": {}, "assertions": [],
 "imagesToInspect": ["pages/home--正常态.png", "pages/home--排序展开.png"],
 "reviewRules": [], "interactionLogic": {"actionTypes": ["navigation"], "checks": []},
 "instructions": ["..."], "requiredOutput": {}}
```

`imagesToInspect` contains both from and to images. Empty images are allowed, but every
rule must still be answered.

## Packet output

```json
{"transitionId": "TR-0037", "verdict": "finding",
 "imagesInspected": ["pages/home--正常态.png", "pages/home--排序展开.png"],
 "ruleResults": [{"ruleId": "UX-05", "status": "finding",
                  "observation": "工具栏从横排变成竖排...",
                  "evidence": ["pages/home--排序展开.png", "src/views/home.vue:30"]}],
 "findings": [{"severity": "major", "confidence": "proven", "ruleId": "UX-05",
               "title": "排序展开后工具栏竖排", "impact": "...",
               "recommendation": "...", "evidence": [...]}]}
```

`verdict`: `pass | finding | insufficient-evidence | needs-runtime-check`.
Rule status: `pass | finding | not-applicable | insufficient-evidence | needs-runtime-check`.

## Submit rejection

Reject: transitionId mismatch; illegal verdict; `imagesInspected` != `imagesToInspect`;
missing/extra rules; rule without observation; `not-applicable` without reason; component
scene layout rule `pass` without control group/orientation/type size/wrapping/boundary;
`finding` with empty findings; illegal ruleId/severity/confidence; finding without
evidence; `proven` without an inspected screenshot.

## Component layout audit

For scenes named 弹窗/抽屉/编辑器/工具栏/浮层/菜单/表单/分页, UX-04/05/06 `pass` must state
the control group, orientation, controls per row, type-size harmony, abnormal wrapping,
overflow/occlusion/edge collision. "布局合理"/"视觉正常" alone fails.

## Interaction logic audit

By action type answer: submit (double submit, refresh, preserve on failure, cancel);
execute (object/env/version, idempotency, progress, recovery, traceability); delete
(scope, confirmation, cancel, recovery); upload/import (format, size, failure, retry,
partial success); batch (selection scope, select-all, partial failure, cancel); query
(filter retention, pagination, empty result, error recovery); navigation (entry, back,
context retention). Unidentifiable type -> `insufficient-evidence`, never default pass.

## Style dependency audit

Scan component-library consumers and style entry points: library CSS imported? only JS?
global style entry effective in build? shared component missing styles affecting multiple
pages? Missing styles are source evidence, not "appearance difference".

## Completion gate

All packets reviewed; every rule answered; every referenced image actually opened;
component layout audit passes; interaction logic audit passes; style issues in
`productDefects`/issue; every finding has an environment reproduction record.
Transition coverage and step coverage are reported separately.
