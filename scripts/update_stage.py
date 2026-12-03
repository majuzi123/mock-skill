#!/usr/bin/env python3
"""Advance or regress the run stage ledger, refusing skipped stages."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import (  # noqa: E402
    load_ledger,
    ledger_set,
    require_root,
    stage_dependencies,
    stage_order,
    stage_status,
    write_json,
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--stage", required=True)
    ap.add_argument("--status", required=True, choices=["in_progress", "passed", "failed"])
    ap.add_argument("--artifact", action="append", default=[])
    ap.add_argument("--allow-regress", action="store_true")
    args = ap.parse_args()

    root = require_root(args.root)
    order = stage_order()
    if args.stage not in order:
        raise SystemExit(f"unknown stage {args.stage}")

    ledger = load_ledger(root)
    current = ledger.get("currentStage")
    if current and current in order and not args.allow_regress:
        if order.index(args.stage) < order.index(current):
            raise SystemExit(f"cannot regress {current} -> {args.stage} without --allow-regress")
        if order.index(args.stage) > order.index(current) + 1:
            raise SystemExit(f"cannot skip stages {current} -> {args.stage}")

    if args.status == "passed" and not args.allow_regress:
        for dep in stage_dependencies()[args.stage]:
            if stage_status(ledger, dep) != "passed":
                raise SystemExit(f"dependency {dep} is not passed")

    if args.status == "failed":
        args.status = "failed"

    ledger = ledger_set(ledger, args.stage, args.status, args.artifact)
    write_json(root / "preview/run/stage-ledger.json", ledger)
    print(f"{args.stage}: {args.status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
