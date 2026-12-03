#!/usr/bin/env python3
"""S8: self-test the review and reproduction guards against known-bad inputs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_reproduction_gate as rep  # noqa: E402
import review_queue as rq  # noqa: E402
from _lib import require_root, write_json  # noqa: E402


def base_packet() -> dict:
    return {
        "transitionId": "TR-0001",
        "transition": {"id": "TR-0001", "action": "打开弹窗", "pageId": "src/views/home"},
        "imagesToInspect": ["pages/home--a.png", "pages/home--b.png"],
        "reviewRules": ["UX-04", "UX-05"],
    }


def base_result() -> dict:
    return {
        "transitionId": "TR-0001",
        "verdict": "pass",
        "imagesInspected": ["pages/home--a.png", "pages/home--b.png"],
        "ruleResults": [
            {"ruleId": "UX-04", "status": "pass", "observation": "控件组横排，字号协调，边界无溢出"},
            {"ruleId": "UX-05", "status": "pass", "observation": "控件组横排，字号协调，边界无溢出"},
        ],
        "findings": [],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)

    checks = []

    def case(name: str, mutate, expect_fail: bool) -> None:
        packet = base_packet()
        result = base_result()
        mutate(packet, result)
        errors = rq.validate(packet, result)
        ok = bool(errors) == expect_fail
        checks.append({"id": name, "ok": ok, "errors": errors})

    case("valid", lambda p, r: None, False)
    case("missing-image", lambda p, r: r["imagesInspected"].pop(), True)
    case("missing-rule", lambda p, r: r["ruleResults"].pop(), True)
    case("unknown-rule", lambda p, r: r["ruleResults"].append({"ruleId": "UX-99", "status": "pass", "observation": "x"}), True)
    case("empty-observation", lambda p, r: r["ruleResults"][0].__setitem__("observation", ""), True)
    case("na-without-reason", lambda p, r: r["ruleResults"][0].update({"status": "not-applicable"}), True)
    case("finding-empty", lambda p, r: r.update({"verdict": "finding"}), True)
    case("bad-severity", lambda p, r: r.update({"verdict": "finding", "findings": [{
        "ruleId": "UX-04", "severity": "huge", "confidence": "candidate",
        "evidence": ["pages/home--a.png"]}]}), True)
    case("proven-no-shot", lambda p, r: r.update({"verdict": "finding", "findings": [{
        "ruleId": "UX-04", "severity": "major", "confidence": "proven",
        "evidence": ["src/views/home.vue:1"]}]}), True)
    case("component-vague-pass", lambda p, r: r["ruleResults"][0].__setitem__("observation", "布局合理"), True)

    rep_checks = []
    good = {"id": "AI-1", "liveCheck": {"status": "confirmed", "environment": "test",
            "url": "https://example.test", "build": "v1", "steps": ["open"],
            "expected": "a", "actual": "b", "evidence": ["pages/a.png"],
            "reproducedAt": "2026-01-01T00:00:00+08:00"}}
    rep_checks.append({"id": "repro-valid", "ok": not rep.validate(good, False)})
    bad = {"id": "AI-2", "liveCheck": {"status": "confirmed", "environment": "test"}}
    rep_checks.append({"id": "repro-missing-evidence", "ok": bool(rep.validate(bad, False))})
    stat = {"id": "AI-3", "liveCheck": {"status": "static-proven", "basis": "source", "evidence": ["src/a.vue:1"]}}
    rep_checks.append({"id": "repro-static", "ok": not rep.validate(stat, False)})

    ok = all(c["ok"] for c in checks) and all(c["ok"] for c in rep_checks)
    report = {"schemaVersion": 1, "ok": ok, "reviewCases": checks, "reproductionCases": rep_checks}
    write_json(root / "preview/run/guard-selftest.json", report)
    for item in checks + rep_checks:
        if not item["ok"]:
            print(f"FAIL {item['id']}", file=sys.stderr)
    print(f"selftest ok={ok} cases={len(checks) + len(rep_checks)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
