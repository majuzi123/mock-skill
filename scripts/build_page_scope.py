#!/usr/bin/env python3
"""S0: finalize 00-scope.json from routes.json plus the user-declared page set."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import compute_page_keys, load_json, require_root, sort_by_id, write_json  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--page", action="append", default=[], help="in-scope page, repeatable")
    ap.add_argument("--exclude", action="append", default=[], help="page::reason[::boundary]")
    ap.add_argument("--mount", default=None)
    ap.add_argument("--note", default=None)
    args = ap.parse_args()

    root = require_root(args.root)
    scope_path = root / "preview/run/00-scope.json"
    routes_path = root / "preview/run/02-inventory/routes.json"
    if not routes_path.exists():
        raise SystemExit("routes.json missing; run preview_scanner.py routes first")
    routes = load_json(routes_path)
    if not str(routes.get("scanner", "")).strip():
        raise SystemExit("routes.json has empty scanner")

    scope = load_json(scope_path) if scope_path.exists() else {}
    pages = sorted({p.strip() for raw in args.page for p in raw.split(",") if p.strip()})
    if not pages:
        pages = sorted(scope.get("pages", []))

    excluded = []
    for raw in args.exclude:
        page, _, rest = raw.partition("::")
        reason, _, boundary = rest.partition("::")
        if not page or not reason:
            raise SystemExit(f"invalid --exclude {raw!r}")
        item = {"page": page.strip(), "reason": reason.strip()}
        if boundary.strip().lower() in ("1", "true", "yes"):
            item["boundary"] = True
        excluded.append(item)
    if not excluded:
        excluded = sorted(scope.get("excluded", []), key=lambda e: e.get("page", ""))
    excluded = sort_by_id(excluded, key="page")

    all_pages = sorted({r["page"] for r in routes.get("routes", [])})
    declared = sorted({*pages, *(e["page"] for e in excluded)})
    overlap = sorted(set(pages) & {e["page"] for e in excluded})
    if overlap:
        raise SystemExit(f"pages and excluded overlap: {overlap}")
    missing = sorted(set(all_pages) - set(declared))
    extra = sorted(set(declared) - set(all_pages))
    if missing or extra:
        raise SystemExit(
            "scope does not partition routes; "
            f"missing={missing} extra={extra}"
        )

    if args.mount is not None:
        scope.setdefault("ownership", {})["mount"] = args.mount
    if args.note is not None:
        scope.setdefault("ownership", {})["note"] = args.note
    scope["pages"] = pages
    scope["excluded"] = excluded
    scope["pageKeys"] = compute_page_keys(pages + [e["page"] for e in excluded])
    scope.setdefault("ownership", {})
    if not scope["ownership"].get("mount"):
        raise SystemExit("ownership.mount is empty; pass --mount")
    if not scope["ownership"].get("note"):
        raise SystemExit("ownership.note is empty; pass --note")

    write_json(scope_path, scope)
    print(f"scope pages={len(pages)} excluded={len(excluded)} keys={len(scope['pageKeys'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
