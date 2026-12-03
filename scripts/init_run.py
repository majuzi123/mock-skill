#!/usr/bin/env python3
"""S0：创建 run 目录、范围骨架、manifest 和阶段账本。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import SCHEMA_VERSION, compute_page_keys, load_ledger, require_root, sort_by_id, write_json  # noqa: E402

DEFAULT_VIEWPORT = {"pc": {"width": 1440, "height": 900, "dpr": 1}}


def parse_viewports(values: list[str]) -> dict:
    viewports = {}
    for raw in values:
        name, _, spec = raw.partition("=")
        if not name or not spec:
            raise SystemExit(f"invalid --viewport {raw!r}; expected name=WIDTHxHEIGHT@DPR")
        size, _, dpr = spec.partition("@")
        w, _, h = size.partition("x")
        try:
            viewports[name] = {"width": int(w), "height": int(h), "dpr": float(dpr or 1)}
        except ValueError as exc:
            raise SystemExit(f"invalid --viewport {raw!r}: {exc}") from exc
    return viewports


def parse_pages(values: list[str]) -> list[str]:
    pages: list[str] = []
    for value in values:
        pages.extend(p.strip() for p in value.split(",") if p.strip())
    return sorted(set(pages))


def parse_excluded(values: list[str]) -> list[dict]:
    excluded = []
    for raw in values:
        page, _, rest = raw.partition("::")
        reason, _, boundary = rest.partition("::")
        if not page or not reason:
            raise SystemExit(f"invalid --excluded {raw!r}; expected page::reason[::boundary]")
        item = {"page": page.strip(), "reason": reason.strip()}
        if boundary.strip().lower() in ("1", "true", "yes"):
            item["boundary"] = True
        excluded.append(item)
    return sort_by_id(excluded, key="page")


def rescan_commands(root: Path) -> dict:
    prefix = f"PROJECT_ROOT={root} python3 preview/tmp/preview_scanner.py"
    return {
        "routes": f"{prefix} routes",
        "branches": f"{prefix} branches",
        "clickmap": f"{prefix} clickmap",
        "navgraph": f"{prefix} navgraph",
        "fields": f"{prefix} fields",
        "branchEval": f"{prefix} branch-eval",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--device", default="pc", choices=["pc", "mobile", "both"])
    ap.add_argument("--viewport", action="append", default=[], help="name=WIDTHxHEIGHT@DPR")
    ap.add_argument("--pages", action="append", default=[])
    ap.add_argument("--excluded", action="append", default=[], help="page::reason[::boundary]")
    ap.add_argument("--mount", default="#app")
    ap.add_argument("--note", default="整页都在本仓库")
    ap.add_argument("--evidence-root", action="append", default=[], help="name=/abs/path")
    ap.add_argument("--default-lang", default="zh_CN")
    ap.add_argument("--version", default="latest")
    args = ap.parse_args()

    root = require_root(args.root)
    pages = parse_pages(args.pages)
    excluded = parse_excluded(args.excluded)
    if not pages and not excluded:
        raise SystemExit("--pages or --excluded is required")

    viewports = parse_viewports(args.viewport) or DEFAULT_VIEWPORT
    if args.device == "pc" and "pc" not in viewports:
        viewports["pc"] = DEFAULT_VIEWPORT["pc"]
    if args.device == "mobile" and "mobile" not in viewports:
        viewports["mobile"] = {"width": 390, "height": 844, "dpr": 3}
    if args.device == "both":
        viewports.setdefault("pc", DEFAULT_VIEWPORT["pc"])
        viewports.setdefault("mobile", {"width": 390, "height": 844, "dpr": 3})

    evidence = {}
    for raw in args.evidence_root:
        name, _, path = raw.partition("=")
        if not name or not path:
            raise SystemExit(f"invalid --evidence-root {raw!r}; expected name=/abs/path")
        evidence[name] = path

    for sub in ("preview/run/02-inventory", "preview/run/sources", "preview/run/assertions",
                "preview/run/roundtrip", "preview/run/live-evidence", "preview/specs",
                "preview/pages", "preview/snapshots", "preview/tmp", "preview/flows"):
        Path(root, sub).mkdir(parents=True, exist_ok=True)

    scope = {
        "projectRoot": str(root),
        "device": args.device,
        "viewports": viewports,
        "pages": sorted(pages),
        "excluded": excluded,
        "ownership": {"mount": args.mount, "note": args.note},
        "evidenceRoots": evidence,
        "version": args.version,
        "pageKeys": compute_page_keys(pages + [e["page"] for e in excluded]),
        "defaultLang": args.default_lang,
        "diagrams": {"asked": False, "edge": False, "flow": False, "sitemap": False},
        "rescan": rescan_commands(root),
    }
    write_json(root / "preview/run/00-scope.json", scope)

    ledger = load_ledger(root)
    ledger["schemaVersion"] = SCHEMA_VERSION
    ledger["currentStage"] = "S0"
    if not any(s.get("stage") == "S0" for s in ledger.get("stages", [])):
        ledger.setdefault("stages", []).append({"stage": "S0", "status": "in_progress", "artifacts": []})
    write_json(root / "preview/run/stage-ledger.json", ledger)

    write_json(root / "preview/run/manifest.json", {
        "schemaVersion": SCHEMA_VERSION,
        "device": args.device,
        "pages": sorted(pages),
        "excluded": [e["page"] for e in excluded],
        "defaultLang": args.default_lang,
        "version": args.version,
    })

    print(f"initialized run at {root / 'preview/run'}")
    print(f"pages={len(pages)} excluded={len(excluded)} viewports={sorted(viewports)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
