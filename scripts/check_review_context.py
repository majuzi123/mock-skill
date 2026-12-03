#!/usr/bin/env python3
"""Check that the review context covers every page and action."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    bundle_path = root / "preview/run/interaction-bundle.json"
    if not bundle_path.exists():
        print("interaction-bundle.json missing; run build_review.py first")
        return 1
    bundle = load_json(bundle_path)
    nodes = {n["id"]: n for n in bundle.get("nodes", [])}
    actions = bundle.get("actions", [])
    pages = sorted(nodes)

    issues = []
    for page, node in nodes.items():
        if not node.get("screenshots"):
            issues.append(f"{page}:missing-screenshot-card")
    for action in actions:
        if action.get("page") not in nodes:
            issues.append(f"{action.get('id')}:page-not-in-bundle")
        if not action.get("source"):
            issues.append(f"{action.get('id')}:missing-source")

    report = {"ok": not issues, "pages": len(pages), "actions": len(actions), "issues": issues}
    write_json(root / "preview/run/review-context.json", report)
    print(f"ok={report['ok']} pages={len(pages)} actions={len(actions)} issues={len(issues)}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
