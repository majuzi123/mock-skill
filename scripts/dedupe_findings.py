#!/usr/bin/env python3
"""S8.5: group findings by likely repair object for human issue deduplication."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402

ELIGIBLE = {"confirmed", "static-proven"}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def source_anchors(finding: dict) -> set[str]:
    out = set()
    for item in finding.get("evidence") or []:
        text = str(item)
        if "://" in text:
            continue
        if "/" in text and not text.startswith("pages/"):
            out.add(text.split("#", 1)[0])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    findings = load_json(run / "ai-findings.json").get("findings", []) if (run / "ai-findings.json").exists() else []
    findings = [f for f in findings if (f.get("liveCheck") or {}).get("status") in ELIGIBLE or f.get("liveStatus") in ELIGIBLE]

    parent = {f.get("id"): f.get("id") for f in findings}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_object: dict[tuple, list[str]] = {}
    by_title: dict[tuple, list[str]] = {}
    by_anchor: dict[str, list[str]] = {}
    for finding in findings:
        fid = finding.get("id")
        if not fid:
            continue
        key = (finding.get("pageId"), finding.get("ruleId"), norm(finding.get("title")).lower())
        by_object.setdefault(key, []).append(fid)
        by_title.setdefault((finding.get("pageId"), norm(finding.get("title")).lower()), []).append(fid)
        for anchor in source_anchors(finding):
            by_anchor.setdefault(anchor, []).append(fid)
    for groups in (by_object, by_title, by_anchor):
        for ids in groups.values():
            for other in ids[1:]:
                union(ids[0], other)

    clusters: dict[str, list[dict]] = {}
    for finding in findings:
        fid = finding.get("id")
        if not fid:
            continue
        clusters.setdefault(find(fid), []).append(finding)

    groups = []
    for cid, items in sorted(clusters.items()):
        items = sorted(items, key=lambda f: f.get("id") or "")
        groups.append({
            "groupId": f"DG-{cid}",
            "findingIds": [f.get("id") for f in items],
            "pageIds": sorted({f.get("pageId") for f in items if f.get("pageId")}),
            "ruleIds": sorted({f.get("ruleId") for f in items if f.get("ruleId")}),
            "titles": sorted({norm(f.get("title")) for f in items}),
            "action": "reuse-one-issue" if len(items) > 1 else "separate-issue",
            "requiresHumanConfirmation": True,
        })
    report = {"schemaVersion": 1, "eligibleStates": sorted(ELIGIBLE), "groups": groups}
    write_json(run / "finding-dedupe.json", report)
    print(f"dedupe groups={len(groups)} findings={len(findings)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
