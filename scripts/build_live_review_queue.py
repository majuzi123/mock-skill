#!/usr/bin/env python3
"""S8.5: build the live reproduction queue from findings, packets and the ledger."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json, write_text  # noqa: E402

TERMINAL = {"confirmed", "static-proven", "not-reproduced", "insufficient-evidence"}
WRITE_ACTIONS = {"submit", "execute", "delete", "upload", "batch"}
WRITE_WORDS = ("新建", "创建", "保存", "提交", "删除", "停用", "清空", "导入", "上传",
               "执行", "重跑", "编辑", "修改", "写入", "批量")
PRIORITY = {"insufficient-evidence": 0, "not-reproduced": 1}
DEFAULT_ORDER = 2


def needs_write(packet: dict, finding: dict) -> bool:
    types = set((packet.get("interactionLogic") or {}).get("actionTypes") or [])
    if types & WRITE_ACTIONS:
        return True
    text = " ".join(str(v) for v in (packet.get("transition") or {}).values())
    text += " " + str(finding.get("title") or "") + " " + str(finding.get("recommendation") or "")
    return any(word in text for word in WRITE_WORDS)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--environment", default=None)
    ap.add_argument("--environment-name", default=None)
    ap.add_argument("--url", default=None)
    ap.add_argument("--build", default=None)
    ap.add_argument("--write-authorized", action="store_true")
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    findings_path = run / "ai-findings.json"
    if not findings_path.exists():
        raise SystemExit("ai-findings.json missing; submit review results first")
    findings = load_json(findings_path).get("findings", [])
    ledger = load_json(run / "transition-review-ledger.json") if (run / "transition-review-ledger.json").exists() else {"entries": []}
    ledger_by_tid = {e.get("transitionId"): e for e in ledger.get("entries", [])}
    config = {}
    if (run / "reproduction-config.json").exists():
        config = load_json(run / "reproduction-config.json")

    environment = args.environment or config.get("environment") or "test"
    environment_name = args.environment_name or config.get("environmentName") or ""
    url = args.url or config.get("url") or ""
    build = args.build or config.get("build") or ""

    queue = []
    skipped = []
    for finding in findings:
        tid = finding.get("transitionId")
        live = finding.get("liveCheck") or {}
        status = live.get("status")
        if status in TERMINAL or live.get("liveReviewComplete") is True:
            skipped.append({"findingId": finding.get("id"), "reason": status or "liveReviewComplete"})
            continue
        packet_path = run / "transition-packets" / f"{tid}.json"
        packet = load_json(packet_path) if packet_path.exists() else {}
        write_required = needs_write(packet, finding)
        blocked = write_required and not args.write_authorized and not config.get("writeAuthorized")
        item = {
            "findingId": finding.get("id"),
            "transitionId": tid,
            "pageId": finding.get("pageId"),
            "ruleId": finding.get("ruleId"),
            "severity": finding.get("severity"),
            "confidence": finding.get("confidence"),
            "title": finding.get("title"),
            "imagesToInspect": packet.get("imagesToInspect") or [],
            "evidence": finding.get("evidence") or [],
            "actionTypes": (packet.get("interactionLogic") or {}).get("actionTypes") or [],
            "environment": environment,
            "environmentName": environment_name,
            "url": url,
            "build": build,
            "writeRequired": write_required,
            "writeAuthorized": bool(args.write_authorized or config.get("writeAuthorized")),
            "state": "blocked-write-authorization" if blocked else "pending",
            "priorLiveCheck": {k: live.get(k) for k in ("status", "note", "actual", "expected") if live.get(k)},
            "ledgerStatus": (ledger_by_tid.get(tid) or {}).get("status"),
        }
        priority = PRIORITY.get(live.get("status"), DEFAULT_ORDER)
        queue.append((priority, finding.get("id") or "", item))

    queue.sort(key=lambda row: (row[0], row[1]))
    items = [row[2] for row in queue]
    report = {
        "schemaVersion": 1,
        "environment": environment,
        "environmentName": environment_name,
        "url": url,
        "build": build,
        "writeAuthorized": bool(args.write_authorized or config.get("writeAuthorized")),
        "items": items,
        "skipped": sorted(skipped, key=lambda s: s["findingId"] or ""),
    }
    write_json(run / "live-review-queue.json", report)
    lines = ["# Live reproduction queue", "",
             f"- environment: {environment} {environment_name}".rstrip(),
             f"- build: {build or '(unset)'}",
             f"- pending: {len(items)}",
             f"- skipped: {len(skipped)}", ""]
    for item in items:
        tag = "BLOCKED" if item["state"].startswith("blocked") else item["state"]
        lines.append(f"- [{tag}] {item['findingId']} {item['title']} (writeRequired={item['writeRequired']})")
    write_text(run / "live-review-queue.md", "\n".join(lines) + "\n")
    print(f"live-queue pending={len(items)} skipped={len(skipped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
