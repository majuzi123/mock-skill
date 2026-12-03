#!/usr/bin/env python3
"""Finalize a run: write a deterministic artifact index with hashes."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_ledger, rel, require_root, sha256_file, write_json  # noqa: E402

SKIP_DIRS = {"tmp", "all_states", "events", "views"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    ledger = load_ledger(root)

    artifacts = []
    for path in sorted(root.joinpath("preview").rglob("*")):
        if not path.is_file():
            continue
        parts = set(path.relative_to(root).parts)
        if parts & SKIP_DIRS:
            continue
        if path.name in {"package-lock.json"}:
            continue
        artifacts.append({"path": rel(path, root), "sha256": sha256_file(path)})

    write_json(root / "preview/run/run-index.json", {
        "schemaVersion": 1,
        "currentStage": ledger.get("currentStage"),
        "artifacts": artifacts,
    })
    print(f"indexed {len(artifacts)} artifacts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
