#!/usr/bin/env python3
"""Validate the stage ledger and required artifacts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import (  # noqa: E402
    load_ledger,
    require_root,
    stage_dependencies,
    stage_order,
    stage_status,
    write_json,
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--json", action="store_true", help="print machine-readable report")
    args = ap.parse_args()

    root = require_root(args.root)
    ledger = load_ledger(root)
    errors: list[str] = []

    stages = ledger.get("stages", [])
    seen = [s.get("stage") for s in stages]
    duplicates = sorted({s for s in seen if seen.count(s) > 1})
    if duplicates:
        errors.append(f"duplicate stages: {duplicates}")
    unknown = sorted(set(seen) - set(stage_order()))
    if unknown:
        errors.append(f"unknown stages: {unknown}")

    current = ledger.get("currentStage")
    if current and current not in stage_order():
        errors.append(f"unknown currentStage: {current}")

    for item in stages:
        stage = item.get("stage")
        if item.get("status") == "passed":
            for dep in stage_dependencies().get(stage, []):
                if stage_status(ledger, dep) != "passed":
                    errors.append(f"{stage} passed but dependency {dep} is {stage_status(ledger, dep)}")
        for artifact in item.get("artifacts", []):
            if not (root / artifact).exists():
                errors.append(f"{stage} artifact missing: {artifact}")

    report = {"ok": not errors, "errors": errors, "currentStage": current}
    if args.json:
        write_json(root / "preview/run/validate-report.json", report)
    print(f"ok={report['ok']} errors={len(errors)}")
    for err in errors:
        print(f" - {err}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
