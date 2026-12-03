#!/usr/bin/env python3
"""S8.5/S9: validate that every finding carries a terminal, evidenced liveCheck."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402

VALID = {"confirmed", "static-proven", "not-reproduced", "insufficient-evidence",
         "blocked-environment", "blocked-write-authorization"}
BLOCKED = {"blocked-environment", "blocked-write-authorization"}


def validate(finding: dict, prefix_fix: bool) -> list[str]:
    fid = finding.get("id") or "?"
    live = finding.get("liveCheck") or {}
    status = live.get("status")
    errors = []
    if status not in VALID:
        return [f"{fid}: illegal or missing status {status!r}"]
    if status == "confirmed":
        for key in ("environment", "url"):
            if not str(live.get(key) or "").strip():
                errors.append(f"{fid}: confirmed missing {key}")
        if not (str(live.get("build") or "").strip() or str(live.get("commit") or "").strip()):
            errors.append(f"{fid}: confirmed missing build/commit")
        for key in ("steps", "evidence"):
            if not live.get(key):
                errors.append(f"{fid}: confirmed missing {key}")
        for key in ("expected", "actual", "reproducedAt"):
            if not str(live.get(key) or "").strip():
                errors.append(f"{fid}: confirmed missing {key}")
        if prefix_fix and not str(live.get("issueUrl") or "").strip():
            errors.append(f"{fid}: prefix-fix requires issueUrl")
    elif status == "static-proven":
        if not str(live.get("basis") or "").strip():
            errors.append(f"{fid}: static-proven missing basis")
        if not live.get("evidence"):
            errors.append(f"{fid}: static-proven missing evidence")
    elif status in BLOCKED:
        if not str(live.get("reason") or live.get("note") or "").strip():
            errors.append(f"{fid}: {status} missing reason")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--mode", default="findings", choices=["findings", "prefix-fix"])
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    path = run / "ai-findings.json"
    findings = load_json(path).get("findings", []) if path.exists() else []
    issues = []
    counts: dict[str, int] = {}
    for finding in findings:
        live = finding.get("liveCheck") or {}
        counts[live.get("status") or "missing"] = counts.get(live.get("status") or "missing", 0) + 1
        issues.extend(validate(finding, args.mode == "prefix-fix"))

    blocked = any((f.get("liveCheck") or {}).get("status") in BLOCKED for f in findings)
    report = {
        "schemaVersion": 1,
        "mode": args.mode,
        "ok": not issues,
        "blocked": blocked,
        "findings": len(findings),
        "states": dict(sorted(counts.items())),
        "issues": issues,
    }
    write_json(run / "reproduction-gate.json", report)
    for err in issues:
        print(f"FAIL {err}", file=sys.stderr)
    print(f"reproduction-gate ok={report['ok']} blocked={blocked} findings={len(findings)}")
    if issues:
        return 1
    if blocked:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
