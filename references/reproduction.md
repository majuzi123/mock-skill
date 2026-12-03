# S8.5 Live Reproduction

Screenshots and source raise candidates; they cannot prove the problem exists in the
current test or production environment. Reproduction happens before an issue.

Default environment is test. Production only with explicit read-only entry and permission.

## `liveCheck`

```json
{
  "status": "confirmed", "environment": "test", "environmentName": "PartUAT",
  "url": "https://example.woa.com/path", "build": "v1.2.3 / tag / build id",
  "commit": "optional", "accountRole": "测试管理员",
  "dataConditions": ["存在至少一条失败结果"],
  "reproducedAt": "2026-12-02T17:00:00+08:00",
  "steps": ["打开页面", "切换到失败明细", "观察结果"],
  "expected": "筛选条件与结果保持一致", "actual": "切换后筛选条件被清空",
  "evidence": ["annotated.png", "dom.json"],
  "writeRequired": false, "issueUrl": "optional", "note": "..."
}
```

## Six states

| State | Meaning |
|---|---|
| confirmed | same problem reproduced in the target environment |
| static-proven | screenshot/source anchor independently proves it without runtime |
| not-reproduced | steps followed but problem absent |
| insufficient-evidence | data/permission/state insufficient to judge |
| blocked-environment | environment/login/build unavailable |
| blocked-write-authorization | reproduction needs a write action without authorization |

`static-proven` needs `basis` and evidence. `blocked-*` are blockers, not passes.

## Queue

`build_live_review_queue.py` reads `ai-findings.json`, `transition-packets/`,
`transition-review-ledger.json`. Skip terminal states (`confirmed`, `not-reproduced`,
`insufficient-evidence`, `static-proven`, `liveReviewComplete=true`). For the rest:
pick the transition and packet, decide whether a write is needed, carry prior notes,
attach images/evidence/environment/URL/build, sort by status priority
(`insufficient-evidence`, `not-reproduced`, others).

## Write recognition

Needs write permission: create/save/submit; delete/disable/clear; import/upload/execute/
rerun; edit/modify/write; batch operations. Source: packet `interactionLogic.checks[].type`
or transition action/state text. Unauthorized write -> `writeRequired: true`,
`blocked-write-authorization`; never execute silently.

## Write-back

One observation may write to a group of findings by finding ID, page, or title. Update
`transition-review-ledger.json` and `ai-findings.json`, optionally annotate screenshots.
Screenshots must exist in the artifact directory, not just be named.

## Gate

`check_reproduction_gate.py --mode findings` checks: every finding has a legal status;
`confirmed` has environment, URL, build/commit, steps, expected, actual, evidence;
`static-proven` has `basis`; `blocked-*` has a reason; environment/write blockage exits
non-zero. Non-zero means S8.5 is `blocked` or `needs_user`, never accepted.

## Issue eligibility

Only `confirmed` and `static-proven` may go to human confirmation and issues.
`not-reproduced` stays in the report but is not issued. `insufficient-evidence` continues
investigation. `blocked-*` resolves environment or authorization first.

## Deduplication

Check existing issues, reproduction context, concrete control or shared component, and
whether one fix task resolves it. Same fix object reuses one issue; different root cause
or fix boundary stays separate. Never merge by title/page/rule alone.

## Issue minimum content

Title; page and device; reproduction steps; expected; actual; environment and version;
account role and data conditions; at least one position-annotated screenshot; source
location; applicable UX rule; impact and recommendation. Referenced images must actually
render remotely, not merely exist locally.
