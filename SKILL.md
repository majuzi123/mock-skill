---
name: h5-interaction-review
description: Audit H5/PC frontend interaction quality from source inventory through rendered offline snapshots, live calibration, UX review and real-site reproduction. Use when a task requires page-state coverage, interaction/UX findings backed by evidence, or an auditable review pipeline rather than ad-hoc clicking.
metadata:
  short-description: Source-inventory + real-page-restoration H5 interaction audit
---

# H5 Interaction Review

Turn an H5 frontend into an auditable evidence chain:

```
source -> inventory -> specs -> mock-backed real render -> offline snapshot + PNG
       -> live calibration -> UX review packets -> live reproduction -> issue/fix/regression
```

The deliverable is not screenshots. It is a record that answers: what was checked,
why it was judged, what evidence supports it, and what is still missing.

## Non-negotiable rules

1. Source code is the source of truth; images are evidence, never guesses.
2. Split states by user-visible differences, not by every code branch.
3. Mock only controls inputs. Never replace page structure, styles, or interaction code.
4. A snapshot must open offline and match its PNG pixel-for-pixel in layout.
5. Live calibration needs sanitized evidence and explainable fidelity scores.
6. A review must actually open the referenced images; filenames do not count.
7. A finding needs live reproduction or an explicit `static-proven` basis.
8. Only human-confirmed issues may enter implementation.
9. Fixes regress against the full state set, not just the touched page.
10. Any "complete/全量" claim requires passing scanners, gates, and verifiable evidence.

## Stages and gates

| Stage | Name | Primary output | Pass condition |
|---|---|---|---|
| S0 | Scope | `preview/run/00-scope.json` | device, viewport, pages, mount, evidence roots, page keys, rescan all present |
| S1 | Environment | `preview/run/01-env.json`, `preview/tmp/` | Playwright opens a page, service/build usable, fonts pass |
| S2 | Inventory | `preview/run/02-inventory/*.json` | five inventories have non-empty `scanner`, IDs stable, rescan works |
| S3 | Specs | `preview/specs/<page>.json` | every branch attributed, each page has main/edge estimates |
| S3b | Branch eval | `branch-eval.json` | covers every branch ID, results traceable |
| S4 | Plan | `preview/PLAN.md` | `gate.js plan` exits 0 |
| S5 | Provenance | `preview/run/sources/<page>.json` | every visible text in main scenes has a verifiable `from` |
| S6 | Render | `snapshots/*.html`, `pages/*.png`, `assertions/*` | main scenes complete, action scenes assert `ok: true` |
| S6b | Live calibration | `live-calibration.json`, `fidelity-report.json` | every page live-calibrated or legally waived, fidelity thresholds met |
| S7 | Audit | `preview/run/AUDIT.json` | `gate.js audit` passes twice with identical `bodySha256` |
| S8 | UX review | `transition-packets/`, `ai-findings.json` | every packet has image-backed rule results |
| S8.5 | Live reproduction | `liveCheck` | every finding has a terminal state and evidence |
| S9 | Fix and regress | issue, MR, release, production check | closed only after merge, release and production verification |

Never skip a stage. `update_stage.py` enforces dependencies; a failed gate returns to the
stage that produced the artifact, not to the audit.

## Roles

- **Fixed programs** (scripts): route/branch/click scanning, screenshots, gates, ID
  generation, set differences. Same input must produce byte-identical output.
- **Agent**: explain conditions, merge equivalent states, prepare business data, read
  images and source to judge UX problems.
- **Human**: page boundary, business expectation, issue acceptance, MR merge, release.

A script written by an Agent is not a fixed program until it has tests, positive and
negative samples, rerun-identity checks, and recorded limitations.

## Entry point

```bash
python3 scripts/init_run.py --root <frontend-root> --pages src/views/home
python3 scripts/bootstrap_preview.py --root <frontend-root>
python3 scripts/check_readiness.py --root <frontend-root>
node preview/tmp/tools/gate.js plan --root <frontend-root>
node preview/tmp/tools/gate.js audit --root <frontend-root>
node preview/tmp/tools/gate.js audit --root <frontend-root> --final --rescan
```

All paths in JSON are project-root relative. Absolute paths appear only in
`00-scope.json.projectRoot` and logs.

## References

Read only what the current stage needs:

- `references/workflow.md` — stage machine, role split, failure routing.
- `references/scope.md` — S0 scope schema, page keys, determinism rules.
- `references/inventory.md` — S2 scanner contract and five inventories.
- `references/spec.md` — S3/S3b scene schema, actions, assertions, blocked reasons.
- `references/render.md` — S6 mock order, actions, serialization, snapshot, PNG.
- `references/live-fidelity.md` — S6b calibration, thresholds, waivers.
- `references/review.md` — S8 review packets, 20 UX rules, submit rejection rules.
- `references/reproduction.md` — S8.5 six states, queue, gate, issue eligibility.
- `references/failure-modes.md` — common mistakes and which gate catches them.
- `references/scripts-index.md` — script table with determinism and known limits.

## Out of scope

This skill covers PC/mobile H5 frontends only. LiteApp, native renderers, and other
hosts are out of scope. It does not auto-judge business correctness, severity, issue
acceptance, merge or release.
