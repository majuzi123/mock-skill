"""Collect quality, time and stability metrics for a completed walkthrough."""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


DEFAULTS = {
    "propose_targets": 0,
    "propose_candidates": 0,
    "propose_executed": 0,
    "propose_action_errors": 0,
    "propose_same_as_baseline": 0,
    "propose_new_states": 0,
    "propose_state_yield": 0.0,
    "propose_content_hits": 0,
    "propose_target_hits": 0,
    "propose_target_status": {},
    "propose_skipped_by_reason": {},
    "propose_action_failure_kinds": {},
    "depth_planned": 0,
    "depth_selected": 0,
    "depth_replays": 0,
    "depth_completed": 0,
    "depth_reviewable": 0,
    "depth_inconclusive_by_reason": {},
    "depth_candidates": 0,
    "depth_review_groups": 0,
    "depth_reviewed_by_llm": 0,
    "depth_guarded_by_reason": {},
    "depth_action_failure_by_reason": {},
    "review_findings_raw": 0,
    "review_issue_keys": 0,
    "review_root_causes": [],
    "review_root_cause_count": 0,
    "review_batch_count": 0,
    "review_batches_with_compare": 0,
    "review_false_positive_sample_count": 0,
    "auto_seconds": 0,
    "review_seconds": 0,
    "wall_seconds": 0,
    "model_calls": 0,
    "model_review_batches": 0,
    "pending": 0,
    "missing_screenshots": 0,
    "needs_runtime_check": 0,
}


def read(path: Path, fallback=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return fallback


def norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def recorded_timestamp(value) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def root_cause_fields(packet: dict) -> dict:
    transition = packet.get("transition") or {}
    depth = (packet.get("depthEvidence") or {}).get("rootCause") or {}
    cause = packet.get("cause") or {}
    # Packets use one stable page slug for both breadth and depth. Some depth
    # builders also retain the human-facing route in rootCause; prefer the
    # shared packet identity so one root cause is not split by URL spelling.
    page = transition.get("pageId") or depth.get("page") or ""
    endpoint = depth.get("endpoint") or cause.get("endpoint") or ""
    operations = depth.get("operations") or cause.get("actions") or ([transition.get("action")] if transition.get("action") else [])
    phenomenon = depth.get("phenomenon") or cause.get("summary") or transition.get("action") or ""
    return {
        "page": page,
        "endpoint": endpoint,
        "operations": [str(x) for x in operations if x],
        "phenomenon": str(phenomenon),
    }


def collect(out: Path, state: dict, review: Path, proposal_ledger: Path, depth_folder: Path | None) -> dict:
    metrics = dict(DEFAULTS)
    metrics["review_root_causes"] = []

    proposal = read(proposal_ledger, {}) if proposal_ledger else {}
    metrics.update((proposal.get("metrics") or {}))

    depth = read(depth_folder / "results.json", {}) if depth_folder else {}
    dm = depth.get("metrics") or {}
    metrics.update(dm)
    if not dm:
        # Functional depth mode has a different result shape. Keep the same
        # quality fields populated without pretending it produced transition pairs.
        functional = read(out / "functional/results.json", {})
        rows = functional.get("results") or []
        skipped = functional.get("skipped") or []
        counts = functional.get("counts") or {}
        metrics.update({
            "depth_planned": len(rows) + len(skipped),
            "depth_selected": len(rows),
            "depth_replays": len(rows),
            "depth_completed": sum(row.get("status") != "inconclusive" for row in rows),
            "depth_reviewable": sum(row.get("status") != "inconclusive" for row in rows),
            "depth_candidates": int(counts.get("candidate") or 0),
            "depth_review_groups": len(functional.get("reviewGroups") or []),
            "depth_inconclusive_by_reason": dict(Counter(
                norm(row.get("note") or "inconclusive")[:120] for row in rows if row.get("status") == "inconclusive"
            )),
        })

    run = review / "preview" / "run"
    packets = {}
    packet_dir = run / "transition-packets"
    if packet_dir.is_dir():
        for path in sorted(packet_dir.glob("*.json")):
            packet = read(path, None)
            if isinstance(packet, dict) and packet.get("transitionId"):
                packets[packet["transitionId"]] = packet
    findings_doc = read(run / "ai-findings.json", {}) if (run / "ai-findings.json").is_file() else {}
    findings = findings_doc.get("findings") or []
    metrics["review_findings_raw"] = len(findings)
    metrics["review_issue_keys"] = len({f.get("issueKey") or f.get("id") for f in findings if f.get("issueKey") or f.get("id")})

    records = []
    for finding in findings:
        packet = packets.get(finding.get("transitionId"), {})
        fields = root_cause_fields(packet)
        issue = norm(finding.get("issueKey") or finding.get("title") or finding.get("id"))
        phenomenon = norm(finding.get("title") or fields.get("phenomenon"))
        base = (norm(fields["page"]), norm(fields["endpoint"]), tuple(norm(x) for x in fields["operations"]))
        records.append({"finding": finding, "fields": fields, "issue": issue, "phenomenon": phenomenon, "base": base})

    # Breadth and depth observations of the same page, endpoint, operation and
    # issue/phenomenon are one root cause. Union exact issue keys and exact
    # titles separately; ambiguous matches remain for human confirmation.
    parent = list(range(len(records)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(indexes):
        if len(indexes) < 2:
            return
        root = find(indexes[0])
        for other in indexes[1:]:
            parent[find(other)] = root

    by_issue = defaultdict(list)
    by_phenomenon = defaultdict(list)
    for index, row in enumerate(records):
        if row["issue"]:
            by_issue[row["base"] + (row["issue"],)].append(index)
        if row["phenomenon"]:
            by_phenomenon[row["base"] + (row["phenomenon"],)].append(index)
    for indexes in list(by_issue.values()) + list(by_phenomenon.values()):
        union(indexes)

    groups = defaultdict(list)
    for index, row in enumerate(records):
        groups[find(index)].append(row)
    roots = []
    for index, rows in enumerate(groups.values(), 1):
        fields = rows[0]["fields"]
        roots.append({
            "rootCauseId": f"RC-{index:04d}",
            "page": fields["page"],
            "endpoint": fields["endpoint"],
            "operations": fields["operations"],
            "phenomenon": " / ".join(dict.fromkeys(
                str(r["finding"].get("title") or r["fields"].get("phenomenon") or "")
                for r in rows if r["finding"].get("title") or r["fields"].get("phenomenon")
            )),
            "findingIds": [r["finding"].get("id") for r in rows],
            "transitionIds": list(dict.fromkeys(r["finding"].get("transitionId") for r in rows)),
            "issueKeys": list(dict.fromkeys(r["finding"].get("issueKey") for r in rows if r["finding"].get("issueKey"))),
            "requiresHumanConfirmation": True,
        })
    metrics["review_root_causes"] = roots
    metrics["review_root_cause_count"] = len(roots)

    ledger = read(run / "transition-review-ledger.json", {}) if (run / "transition-review-ledger.json").is_file() else {}
    entries = ledger.get("entries") or []
    batches = set()
    compare_batches = set()
    for entry in entries:
        together = tuple(sorted(entry.get("comparedTogether") or []))
        key = together or (entry.get("transitionId"),)
        batches.add(key)
        if len(together) > 1:
            compare_batches.add(together)
    receipt_paths = sorted((run / "review-batches").glob("*.json")) if (run / "review-batches").is_dir() else []
    receipts = [doc for path in receipt_paths if isinstance(doc := read(path, None), dict)]
    metrics["review_batch_count"] = len(receipts) or len(batches)
    metrics["review_batches_with_compare"] = (
        sum(bool(doc.get("compare")) and len(doc.get("ids") or []) > 1 for doc in receipts)
        if receipts else len(compare_batches)
    )
    metrics["model_review_batches"] = metrics["review_batch_count"] if (findings or entries) else 0
    if depth_folder:
        metrics["depth_reviewed_by_llm"] = sum(
            1 for entry in entries
            if str(entry.get("transitionId", "")).startswith("DR-") and entry.get("status") != "pending"
        )

    sample = read(review / "false-positive-sample.json",
                  read(run / "false-positive-sample.json", []))
    if isinstance(sample, dict):
        sample = sample.get("findings") or sample.get("sample") or []
    metrics["review_false_positive_sample_count"] = len(sample) if isinstance(sample, list) else 0

    done = (state or {}).get("done") or {}
    review_seconds = ((done.get("review") or {}).get("seconds") or 0)
    auto_seconds = sum((entry.get("seconds") or 0) for name, entry in done.items()
                       if name not in {"review", "summary"})
    metrics["review_seconds"] = review_seconds
    metrics["auto_seconds"] = auto_seconds
    started = ((state or {}).get("run") or {}).get("startedAt")
    if started:
        # A later summary-only rerun must not inflate the walkthrough span.
        completed = [recorded_timestamp(entry.get("at")) for name, entry in done.items()
                     if name != "summary" and isinstance(entry, dict)]
        completed = [value for value in completed if value is not None and value >= float(started)]
        end = max(completed) if completed else time.time()
        metrics["wall_seconds"] = max(0, round(end - float(started)))
    metrics["model_calls"] = int(((state or {}).get("usage") or {}).get("modelCalls") or 0)

    metrics["pending"] = sum(1 for entry in entries if entry.get("status") == "pending")
    metrics["needs_runtime_check"] = sum(1 for entry in entries if entry.get("status") == "needs-runtime-check")
    packet_missing = sum(
        1 for packet in packets.values() for image in (packet.get("imagesToInspect") or [])
        if not (review / "preview" / image).is_file()
    )
    # A selected breadth state without a screenshot never reaches a packet:
    # states-to-review.js has to skip it. Count that selection gap directly so
    # the stability metric cannot report zero while SUMMARY.md lists the file.
    selection = review / "select.txt"
    selected_missing = 0
    if selection.is_file():
        for key in selection.read_text(encoding="utf-8").splitlines():
            key = key.strip()
            if key and not (out / "5-render" / f"{key}.png").is_file():
                selected_missing += 1
    # Depth pairs already resolve missing source screenshots to an explicit
    # inconclusive category before packet construction. Include those evidence
    # records so the stability counter does not silently report zero.
    depth_missing = int((metrics.get("depth_inconclusive_by_reason") or {}).get("missing_screenshot") or 0)
    metrics["missing_screenshots"] = packet_missing + selected_missing + depth_missing
    return metrics
