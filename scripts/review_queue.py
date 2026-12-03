#!/usr/bin/env python3
"""S8: list, show and submit transition review results with strict validation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402

VERDICTS = {"pass", "finding", "insufficient-evidence", "needs-runtime-check"}
RULE_STATUS = {"pass", "finding", "not-applicable", "insufficient-evidence", "needs-runtime-check"}
SEVERITY = {"blocker", "critical", "major", "minor", "trivial"}
CONFIDENCE = {"proven", "candidate"}
COMPONENT_WORDS = ("弹窗", "抽屉", "编辑器", "工具栏", "浮层", "菜单", "表单", "分页")
LAYOUT_WORDS = ("控件组", "横排", "纵排", "字号", "换行", "边界", "溢出", "遮挡", "贴边")


def validate(packet: dict, result: dict) -> list[str]:
    errors: list[str] = []
    if result.get("transitionId") != packet.get("transitionId"):
        errors.append("transitionId mismatch")
    if result.get("verdict") not in VERDICTS:
        errors.append(f"illegal verdict {result.get('verdict')!r}")

    expected_images = set(packet.get("imagesToInspect") or [])
    inspected = result.get("imagesInspected") or []
    if set(inspected) != expected_images:
        errors.append(f"imagesInspected mismatch: expected {sorted(expected_images)} got {sorted(set(inspected))}")

    expected_rules = list(packet.get("reviewRules") or [])
    results = result.get("ruleResults") or []
    got_rules = [r.get("ruleId") for r in results]
    if sorted(got_rules) != sorted(expected_rules):
        errors.append("ruleResults must contain exactly the reviewRules")

    scene_text = " ".join(str(v) for v in (packet.get("transition") or {}).values())

    for item in results:
        rule_id = item.get("ruleId")
        status = item.get("status")
        observation = (item.get("observation") or "").strip()
        if status not in RULE_STATUS:
            errors.append(f"{rule_id}: illegal status {status!r}")
        if not observation:
            errors.append(f"{rule_id}: missing observation")
        if status == "not-applicable" and not (item.get("reason") or "").strip():
            errors.append(f"{rule_id}: not-applicable requires reason")
        if status == "pass" and any(w in scene_text for w in COMPONENT_WORDS) and rule_id in {"UX-04", "UX-05", "UX-06"}:
            if not any(w in observation for w in LAYOUT_WORDS):
                errors.append(f"{rule_id}: component layout pass lacks control-group/orientation/type/wrap/boundary observation")

    findings = result.get("findings") or []
    if result.get("verdict") == "finding" and not findings:
        errors.append("verdict=finding requires findings")

    for finding in findings:
        if finding.get("ruleId") not in expected_rules:
            errors.append(f"finding illegal ruleId {finding.get('ruleId')!r}")
        if finding.get("severity") not in SEVERITY:
            errors.append(f"finding illegal severity {finding.get('severity')!r}")
        if finding.get("confidence") not in CONFIDENCE:
            errors.append(f"finding illegal confidence {finding.get('confidence')!r}")
        evidence = finding.get("evidence") or []
        if not evidence:
            errors.append("finding missing evidence")
        if finding.get("confidence") == "proven":
            if not any(str(e).startswith("pages/") and str(e).split("#", 1)[0] in {i.split("#", 1)[0] for i in inspected} for e in evidence):
                errors.append("proven finding must cite an inspected screenshot")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["list", "show", "submit"])
    ap.add_argument("value", nargs="?", help="transition id or result file")
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    packets_dir = run / "transition-packets"
    ledger_path = run / "transition-review-ledger.json"
    ledger = load_json(ledger_path)
    entries = {e["transitionId"]: e for e in ledger.get("entries", [])}

    if args.action == "list":
        pending = sorted(tid for tid, e in entries.items() if e.get("status") == "pending")
        print("\n".join(pending))
        return 0

    if not args.value:
        raise SystemExit("show/submit requires a value")

    if args.action == "show":
        path = packets_dir / f"{args.value}.json"
        if not path.exists():
            raise SystemExit(f"packet not found: {args.value}")
        print(path.read_text(encoding="utf-8"))
        return 0

    result_path = Path(args.value)
    if not result_path.exists():
        raise SystemExit(f"result file not found: {result_path}")
    result = load_json(result_path)
    tid = result.get("transitionId")
    packet_path = packets_dir / f"{tid}.json"
    if not packet_path.exists():
        raise SystemExit(f"packet not found for {tid}")
    packet = load_json(packet_path)
    errors = validate(packet, result)
    if errors:
        for err in errors:
            print(f"REJECT {err}", file=sys.stderr)
        return 1

    findings_path = run / "ai-findings.json"
    existing = load_json(findings_path).get("findings", []) if findings_path.exists() else []
    existing = [f for f in existing if f.get("transitionId") != tid]
    for index, finding in enumerate(result.get("findings") or [], start=1):
        existing.append({
            "id": f"AI-{tid}-{index:02d}",
            "transitionId": tid,
            "pageId": packet.get("transition", {}).get("pageId"),
            "ruleId": finding.get("ruleId"),
            "severity": finding.get("severity"),
            "confidence": finding.get("confidence"),
            "title": finding.get("title"),
            "impact": finding.get("impact"),
            "recommendation": finding.get("recommendation"),
            "evidence": finding.get("evidence") or [],
            "status": "pending",
        })
    existing.sort(key=lambda f: f["id"])
    write_json(findings_path, {"findings": existing})

    results_dir = run / "transition-results"
    write_json(results_dir / f"{tid}.json", result)

    entries[tid] = {"transitionId": tid, "status": result.get("verdict"), "findings": [f["id"] for f in existing if f.get("transitionId") == tid]}
    ledger["entries"] = [entries[k] for k in sorted(entries)]
    write_json(ledger_path, ledger)

    reviewed = sum(1 for e in ledger["entries"] if e.get("status") != "pending")
    coverage = load_json(run / "coverage-report.json") if (run / "coverage-report.json").exists() else {"schemaVersion": 1}
    coverage["transitionCoverage"] = {"total": len(ledger["entries"]), "reviewed": reviewed}
    write_json(run / "coverage-report.json", coverage)
    print(f"accepted {tid} verdict={result.get('verdict')} reviewed={reviewed}/{len(ledger['entries'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
