#!/usr/bin/env python3
"""S6b: validate live calibration records and fidelity thresholds."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json, write_text  # noqa: E402

THRESHOLDS = {"structure": 0.95, "data": 0.85, "visual": 0.80}
WAIVER_REASONS = {"no-live-access", "sensitive-data", "page-unreachable", "state-not-reproducible"}
MAX_SYNTHETIC_RATIO = 0.20


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)

    scope = load_json(root / "preview/run/00-scope.json")
    cal_path = root / "preview/run/live-calibration.json"
    if not cal_path.exists():
        errors = [{"page": p, "error": "missing live-calibration record"} for p in scope.get("pages", [])]
        write_json(root / "preview/run/fidelity-report.json", {"ok": False, "errors": errors})
        print(f"ok=False errors={len(errors)}")
        return 1

    cal = load_json(cal_path)
    pages = {item.get("page"): item for item in cal.get("pages", [])}
    errors: list[dict] = []
    warnings: list[dict] = []
    synthetic = 0

    for page in scope.get("pages", []):
        item = pages.get(page)
        if not item:
            errors.append({"page": page, "error": "missing record"})
            continue
        source = item.get("fixtureSource")
        if source == "synthetic":
            synthetic += 1
            waiver = item.get("waiver") or {}
            if waiver.get("reason") not in WAIVER_REASONS:
                errors.append({"page": page, "error": "invalid waiver reason"})
            evidence = waiver.get("evidence") or []
            if not evidence:
                errors.append({"page": page, "error": "waiver without evidence"})
            for ev in evidence:
                if not (root / ev).exists():
                    errors.append({"page": page, "error": f"missing waiver evidence {ev}"})
        elif source == "live":
            for key in ("liveUrl", "capturedAt", "dataFingerprint"):
                if not item.get(key):
                    errors.append({"page": page, "error": f"missing {key}"})
            if item.get("sanitized") is not True:
                errors.append({"page": page, "error": "sanitized must be true"})
            evidence = item.get("evidence") or []
            if not evidence:
                errors.append({"page": page, "error": "missing live evidence"})
            for ev in evidence:
                if not (root / ev).exists():
                    errors.append({"page": page, "error": f"missing evidence file {ev}"})
            counts = item.get("counts") or {}
            for key in ("liveRows", "localRows", "liveColumns", "localColumns"):
                if not isinstance(counts.get(key), int):
                    errors.append({"page": page, "error": f"missing counts.{key}"})
            if isinstance(counts.get("liveRows"), int) and isinstance(counts.get("localRows"), int):
                if counts["liveRows"] != counts["localRows"]:
                    warnings.append({"page": page, "warning": "row count differs; explain in note"})
        else:
            errors.append({"page": page, "error": f"invalid fixtureSource {source!r}"})

        fidelity = item.get("fidelity") or {}
        for metric, threshold in THRESHOLDS.items():
            value = fidelity.get(metric)
            if not isinstance(value, (int, float)):
                errors.append({"page": page, "error": f"missing fidelity.{metric}"})
            elif value < threshold:
                errors.append({"page": page, "error": f"fidelity.{metric}={value} below {threshold}"})

    total = len(scope.get("pages", [])) or 1
    ratio = synthetic / total
    if ratio > MAX_SYNTHETIC_RATIO:
        errors.append({"page": "*", "error": f"synthetic ratio {ratio:.2%} exceeds 20%"})

    report = {
        "ok": not errors,
        "pages": total,
        "synthetic": synthetic,
        "syntheticRatio": round(ratio, 4),
        "thresholds": THRESHOLDS,
        "errors": errors,
        "warnings": warnings,
    }
    write_json(root / "preview/run/fidelity-report.json", report)
    lines = ["# Fidelity report", "", f"- ok: {report['ok']}", f"- pages: {total}",
             f"- synthetic: {synthetic} ({ratio:.2%})", "", "## Errors", ""]
    lines += [f"- {e['page']}: {e['error']}" for e in errors] or ["- none"]
    lines += ["", "## Warnings", ""] + ([f"- {w['page']}: {w['warning']}" for w in warnings] or ["- none"])
    write_text(root / "preview/run/fidelity.md", "\n".join(lines) + "\n")
    print(f"ok={report['ok']} pages={total} synthetic={synthetic} errors={len(errors)} warnings={len(warnings)}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
