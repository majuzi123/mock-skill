#!/usr/bin/env python3
"""S8.5: write live observations back to findings and the transition ledger."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402

VALID = {"confirmed", "static-proven", "not-reproduced", "insufficient-evidence",
         "blocked-environment", "blocked-write-authorization"}


def evidence_files(live: dict) -> list[str]:
    out = []
    for item in live.get("evidence") or []:
        text = str(item).split("#", 1)[0]
        if "://" in text:
            continue
        out.append(text)
    return out


def resolve_evidence(root: Path, rel: str) -> Path | None:
    candidates = [root / rel, root / "preview" / rel, root / "preview/pages" / rel,
                  root / "preview/run/live-evidence" / rel]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--input", required=True, help="JSON file with one observation or a list")
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    data = load_json(args.input)
    observations = data if isinstance(data, list) else [data]

    findings_path = run / "ai-findings.json"
    findings = load_json(findings_path).get("findings", []) if findings_path.exists() else []
    ledger_path = run / "transition-review-ledger.json"
    ledger = load_json(ledger_path) if ledger_path.exists() else {"entries": []}

    applied = 0
    errors = []
    for obs in observations:
        live = obs.get("liveCheck") if isinstance(obs.get("liveCheck"), dict) else obs
        if live.get("status") not in VALID:
            errors.append(f"illegal status {live.get('status')!r}")
            continue
        for rel in evidence_files(live):
            if resolve_evidence(root, rel) is None:
                errors.append(f"evidence not found: {rel}")
        if errors:
            continue
        selectors = {k: obs.get(k) for k in ("findingId", "id", "pageId", "title") if obs.get(k)}
        matched = []
        for finding in findings:
            if selectors.get("findingId") and finding.get("id") != selectors["findingId"]:
                continue
            if selectors.get("id") and finding.get("id") != selectors["id"]:
                continue
            if selectors.get("pageId") and finding.get("pageId") != selectors["pageId"]:
                continue
            if selectors.get("title") and finding.get("title") != selectors["title"]:
                continue
            if not selectors:
                continue
            matched.append(finding)
        if not matched:
            errors.append(f"no finding matched {selectors}")
            continue
        for finding in matched:
            finding["liveCheck"] = live
            finding["liveStatus"] = live.get("status")
            applied += 1
            for entry in ledger.get("entries", []):
                if entry.get("transitionId") == finding.get("transitionId"):
                    entry["liveCheck"] = live
                    entry["liveStatus"] = live.get("status")

    if errors:
        for err in errors:
            print(f"REJECT {err}", file=sys.stderr)
        return 1

    findings.sort(key=lambda f: f.get("id") or "")
    write_json(findings_path, {"findings": findings})
    write_json(ledger_path, ledger)
    print(f"applied live observations to {applied} findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
