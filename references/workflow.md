# Workflow

## Five layers

| Layer | Responsibility | Typical artifacts |
|---|---|---|
| Spec | stages, roles, fields, gates, prohibitions | `SKILL.md`, this file |
| Orchestration | advance the state machine, dispatch roles, handle blockers | `00-scope.json`, `PLAN.md`, stage ledger |
| Scanning | extract pages, conditions, clicks, transitions, fields | `02-inventory/*.json` |
| Runtime | start the real frontend, install mocks, act, assert, serialize, screenshot | `snapshots/`, `pages/`, `assertions/` |
| Audit | deterministic set differences and gates | `AUDIT.json`, `fidelity-report.json`, `review-coverage.json` |

Orchestration never produces role content. Scanner reports only facts present in code.
Runtime never accepts its own work. Audit never passes anything by "looks about right".

## Stage ledger

`preview/run/stage-ledger.json`:

```json
{
  "schemaVersion": 1,
  "currentStage": "S2",
  "stages": [
    {"stage": "S0", "status": "passed", "artifacts": ["preview/run/00-scope.json"]},
    {"stage": "S1", "status": "passed", "artifacts": ["preview/run/01-env.json"]},
    {"stage": "S2", "status": "in_progress", "artifacts": []}
  ]
}
```

Rules:
- `update_stage.py` refuses to skip a stage or advance with an unmet dependency.
- A gate failure sets the stage back to the producer of the failed artifact.
- `currentStage` is the only place stage state is stored.

## Failure routing

| Failure | Route back to |
|---|---|
| missing/invalid scope fields | S0 |
| Playwright/build/font unavailable | S1 |
| scanner output not deterministic | S2 |
| branch without owner, missing estimate | S3 |
| branch-eval incomplete or unknown branch | S3b |
| plan gate failure | S4 |
| text without verifiable source | S5 |
| render/assert/snapshot failure | S6 |
| fidelity below threshold, synthetic > 20% | S6b |
| audit set difference | S7 |
| packet shape, unread images, missing rule | S8 |
| reproduction gate failure | S8.5 |

## Human checkpoints

Only these require a human decision: page boundary, business expectation,
whether a finding is accepted, whether an MR is merged, whether to release.
Everything else is script-verified or Agent-produced with evidence.

## Deliverable question

Every stage must be able to answer:
- What was the input?
- What did we produce?
- What is the evidence?
- What is still missing and why?
