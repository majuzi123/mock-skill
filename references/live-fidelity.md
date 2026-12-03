# S6b Live Calibration and Fidelity

Mock states are calibrated against the real site to restore real data and interaction
differences.

## Flow

1. Environment probe: URL, environment, identity, version, feature switches, read-only.
2. Read-only page collection: screenshots, visible copy summary, DOM summary, key
   network response summary (never hidden credentials), empty/error/no-permission states,
   row/column counts, state labels, capture time, build, role, data conditions.
3. Sanitize data.
4. Compare mock vs live.
5. Dual-track comparison: visual and semantic differences recorded separately.
6. Sign-off: unclear representativeness or unexplainable difference -> `needs_user`.

Default read-only. Create/edit/delete/import/execute/rerun/stop/rename/bind repo/submit
case/send message/create issue/change permission/config/release all require immediate
authorization.

## `live-calibration.json`

```json
{
  "baseline": "<frontend commit>",
  "capturedAt": "2026-12-02T17:00:00+08:00",
  "pages": [{
    "page": "src/pages/Target/index",
    "liveUrl": "https://example.woa.com/#/target/list?value=DailyRegression",
    "capturedAt": "2026-12-02T17:00:00+08:00",
    "fixtureSource": "live",
    "sanitized": true,
    "dataFingerprint": "sha256:...",
    "counts": {"liveRows": 5, "localRows": 5, "liveColumns": 10, "localColumns": 10},
    "fidelity": {"structure": 1.0, "data": 0.92, "visual": 0.88},
    "evidence": ["preview/run/live-evidence/target-index.png"]
  }]
}
```

## Thresholds

| Metric | Threshold | Meaning |
|---|---|---|
| structure | = 0.95 | skeleton, blocks, control groups, hierarchy |
| data | = 0.85 | rows, columns, fields, state labels, empty semantics |
| visual | = 0.80 | color, type size, spacing, icons, truncation, overflow |

Scores must be explainable from screenshots, DOM, counts and state summary.

## Waivers

`fixtureSource: synthetic` requires a legal `waiver.reason`: `no-live-access`,
`sensitive-data`, `page-unreachable`, `state-not-reproducible`, plus evidence (screenshot,
DOM summary, network summary, note). "Could not get it" alone is invalid.

## Synthetic ratio

More than 20% of in-scope pages with `fixtureSource: synthetic` fails immediately.
Waivers cannot be used to bypass calibration wholesale.

## Gate (`check_live_fidelity.py`)

1. every in-scope page has a record;
2. `fixtureSource` is `live` or `synthetic`;
3. synthetic has a legal waiver and existing evidence;
4. live has URL, capture time, `sanitized: true`, data fingerprint;
5. live has evidence files;
6. counts exist;
7. row mismatch is a warning requiring explanation;
8. all three fidelity metrics meet thresholds;
9. synthetic ratio <= 20%.

Writes `fidelity-report.json` and `fidelity.md`; non-zero exit blocks S3 acceptance.

## Difference classes

`source_exact`, `fixture_effect`, `live_only`, `mock_state_defect`, `live_defect`,
`insufficient_evidence`.
