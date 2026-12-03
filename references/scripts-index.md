# Scripts Index

"Deterministic" means same input yields same output; it does not mean correct.
Scripts not listed here are not delivery evidence.

## Orchestration and gates

| Script | Purpose | Determinism | Input | Output | Known limits | Test |
|---|---|---|---|---|---|---|
| `scripts/init_run.py` | create run dir, manifest, ledger, scope skeleton | deterministic | CLI/repo | `00-scope.json`, ledger | needs confirmed scope facts | `test_scope.py` |
| `scripts/start_run.py` | init + readiness in one command | deterministic | CLI | run + readiness | network/permission blocks | smoke |
| `scripts/prepare_workspace.py` | clone/checkout isolated workspace | deterministic | repo URL/commit | workspace | network required | smoke |
| `scripts/bootstrap_preview.py` | copy toolchain, generate starter inventory | deterministic | root | `preview/tmp/`, inventory | starter is incomplete | `test_scanner_determinism.py` |
| `scripts/preview_scanner.py` | starter routes/branches/clickmap | deterministic | source tree | 5 JSON | navgraph/fields empty | `test_scanner_determinism.py` |
| `scripts/check_readiness.py` | check Python/Node/Git/browser/toolchain | deterministic | root | `01-env.json` | only encoded conditions | `test_render_gate.py` |
| `scripts/build_page_scope.py` | build scope from routes + user pages | deterministic | routes/CLI | `00-scope.json` | needs routes first | `test_scope.py` |
| `scripts/build_page_use_cases.py` | page-level use cases from scope | deterministic | scope | `use-cases.json` | business semantics need review | `test_scope.py` |
| `scripts/check_review_context.py` | check review context coverage | deterministic | bundle | coverage | only declared dimensions | `test_review_queue.py` |
| `scripts/update_stage.py` | advance stage, refuse skipping | deterministic | ledger | ledger | dependencies hard-coded | `test_scope.py` |
| `scripts/validate_run.py` | validate ledger and artifact index | deterministic | run dir | report | cannot prove business correctness | `test_scope.py` |
| `scripts/finalize_run.py` | finalize run, write index | deterministic | run dir | `run-index.json` | — | `test_scope.py` |
| `scripts/bootstrap_audit.py` | audit entry bootstrap | deterministic | root | AUDIT skeleton | — | `test_render_gate.py` |
| `tools/gate.js` | plan/audit set differences | deterministic | root | exit code, AUDIT | checks are only what is coded | `test_negative.py` |
| `scripts/selftest_guards.py` | self-test gate rules | deterministic | repo | exit code | covers written tests only | `test_negative.py` |

## Render and fidelity

| Script | Purpose | Determinism | Known limits |
|---|---|---|---|
| `tools/shot.js` | open existing snapshot, screenshot | deterministic | does not build pages, click or mock |
| `tools/render.js` | batch screenshots from specs | deterministic | requires existing snapshots |
| `tools/normalize-snapshot.js` | repair hoisted layout/lists/header/images | deterministic | only recognized DOM issues |
| `tools/fonts.js` | font stack and fallback | deterministic | requires font files |
| `tools/browser.js` | resolve locked Playwright/Chromium | deterministic | needs lockfile install |
| `tools/embed-check.js` | check PDF image downsampling | deterministic | compares width only |
| `tools/flow.js` | flow diagram PDF | deterministic | needs flow definition + shots |
| `tools/sitemap.js` | page relationship PDF | deterministic | needs navgraph + sitemap + shots |
| `tools/load-specs.js` | load and shape-check specs | deterministic | — |
| `scripts/check_live_fidelity.py` | validate calibration records | deterministic | does not collect live data |

## Review, reproduction, reporting

| Script | Purpose | Determinism | Known limits |
|---|---|---|---|
| `scripts/build_review.py` | build nodes/edges/actions + HTML | deterministic | missing inputs leave evidence gaps |
| `scripts/review_method.py` | emit rules, transitions, packets | deterministic generation | conclusions filled by Agent |
| `scripts/ai_inputs.py` | evidence cards, journeys, coverage | deterministic | depends on input completeness |
| `scripts/review_queue.py` | claim packets, validate results | deterministic validation | cannot judge business correctness |
| `scripts/enrich_review_packets.py` | add source anchors and goals | deterministic | missing mapping -> insufficient-evidence |
| `scripts/audit_component_layout.py` | check layout observations | deterministic | only coded component/layout words |
| `scripts/audit_interaction_logic.py` | check action-type questions | deterministic | not a substitute for real interaction |
| `scripts/check_style_deps.py` | scan component-library style imports | deterministic | project aliases need adaptation |
| `scripts/human_report.py` | render human-readable report | deterministic | — |
| `scripts/build_live_review_queue.py` | build reproduction queue | deterministic | write detection is rule-based |
| `scripts/apply_live_review.py` | write observations back | deterministic | observations come from Agent |
| `scripts/check_reproduction_gate.py` | validate liveCheck | deterministic | — |
| `scripts/dedupe_findings.py` | rule-based dedupe | deterministic | final merge needs human |
| `scripts/annotate_screenshot.py` | annotate screenshot regions | deterministic | — |
| `scripts/check_issue_evidence.py` | verify issue images reachable | deterministic | depends on platform |
| `scripts/apply_review_updates.py` | apply ledger updates | deterministic | — |
