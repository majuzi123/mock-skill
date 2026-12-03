# Failure Modes

| Mistake | Consequence | Gate that catches it |
|---|---|---|
| Regex-only routes | dynamic imports/aliases lose pages | route count vs directory spot check |
| Only `@click` | data clicks/custom events lost | clickmap vs control spot check |
| navgraph matches only call line | variable/helper jumps lost | orphan page, `flow-closure` |
| Fixed-length function body | reads next function, fake edges | source spot check, rescan diff |
| States split too finely | image/cost explosion | `estimate` vs actual scene count |
| Every branch becomes a scene | duplicate equivalent pictures | scene ID/picture dedupe check |
| Missing sources | copy not verifiable | `provenance` |
| Wrong mock level | incomplete page structure | runtime assertion failure |
| Mock retry endpoint first | page stuck after main failure | stable-state check |
| Snapshot keeps `script` | state changes on reopen | `snapshot-inline` |
| External resources not inlined | broken offline | `snapshot-inline` |
| Font falls back to Songti | untrustworthy screenshot | `font` |
| Page key collision | files overwrite each other | page key uniqueness |
| Image without width/height | layout jumps on reopen | `icon-box` |
| No assertion after action | state unproven | `interaction-assert` |
| Assertion says "page exists" | false pass | manual spot check + assertion quality |
| Live site only main flow | empty/error uncalibrated | missing `live-calibration` page |
| All fixtures waived | no real calibration | synthetic ratio > 20% |
| Pass without looking | unsupported rule conclusion | `imagesInspected` |
| Pass without observation | empty judgment | `observation` required |
| Layout says "normal" | misses vertical/overflow/wrap | `component-layout-audit` |
| Finding issued without reproduction | false issue reaches dev | `reproduction-gate` |
| Issue not deduplicated | duplicate tickets | dedupe + issue ledger |
| Fix regresses only one page | shared component regression | S9 full state set |

## Determinism vs correctness

Determinism only means "same input, same output". A scanner that misses 30% of pages can
miss them identically every time. Therefore every Agent-written script needs: code review;
positive samples; negative samples; rerun identity; human sampling; recorded limitations.

Required negative tests: delete a main PNG; delete a branch owner; delete an external
exit; add an external resource to a snapshot; add `script` back; set an assertion
`ok=false`; set the font probe to Songti; set synthetic ratio to 30%; write a `liveCheck`
with only `status`; drop one `imagesInspected`; drop one rule result; make a `proven`
finding cite only source and no screenshot. All must fail with a locatable error.
