#!/usr/bin/env python3
"""Derive page-level use cases from scope and specs (deterministic)."""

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
    scope = load_json(root / "preview/run/00-scope.json")

    pages = []
    for page in scope.get("pages", []):
        spec_path = root / "preview/specs" / f"{page}.json"
        spec = load_json(spec_path) if spec_path.exists() else {}
        scenes = spec.get("scenarios", [])
        pages.append({
            "page": page,
            "main": sum(1 for s in scenes if (s.get("tier") or "main") == "main"),
            "edge": sum(1 for s in scenes if s.get("tier") == "edge"),
            "actions": sum(1 for s in scenes if s.get("actions")),
            "feeds": sorted({f for s in scenes for f in s.get("feeds", [])}),
        })
    write_json(root / "preview/run/use-cases.json", {"pages": pages})
    print(f"use cases: {len(pages)} pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
