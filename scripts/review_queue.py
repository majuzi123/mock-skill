#!/usr/bin/env python3
"""S8：列出、查看并严格校验转换审查结果。"""

from __future__ import annotations

import argparse
import fcntl
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402

VERDICTS = {"pass", "finding", "insufficient-evidence", "needs-runtime-check"}
RULE_STATUS = {"pass", "finding", "not-applicable", "insufficient-evidence", "needs-runtime-check"}
SEVERITY = ("blocker", "critical", "major", "minor", "trivial")
CONFIDENCE = {"proven", "candidate"}
COMPONENT_WORDS = ("弹窗", "抽屉", "编辑器", "工具栏", "浮层", "菜单", "表单", "分页")
LAYOUT_WORDS = ("控件组", "横排", "纵排", "字号", "换行", "边界", "溢出", "遮挡", "贴边")


def validate(packet: dict, result: dict, *, require_issue_key: bool = False, findings_only: bool = False) -> list[str]:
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
    if findings_only:
        if len(set(got_rules)) != len(got_rules) or not set(got_rules) <= set(expected_rules):
            errors.append("ruleResults may name each of the reviewRules once at most")
        if any(r.get("status") in {"pass", "not-applicable"} for r in results):
            errors.append("leave out the rules that pass or do not apply")
    elif sorted(got_rules) != sorted(expected_rules):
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
        if require_issue_key or "issueKey" in finding:
            key = finding.get("issueKey")
            if not isinstance(key, str) or not key.strip():
                errors.append("each finding needs a non-empty issueKey for its triggering cause and failure")
        if finding.get("ruleId") not in expected_rules:
            errors.append(f"finding illegal ruleId {finding.get('ruleId')!r}")
        if finding.get("severity") not in SEVERITY:
            errors.append(f"finding illegal severity {finding.get('severity')!r}")
        if finding.get("confidence") not in CONFIDENCE:
            errors.append(f"finding illegal confidence {finding.get('confidence')!r}")
        evidence = finding.get("evidence") or []
        if not isinstance(evidence, list) or not evidence or not all(isinstance(e, str) and e.strip() for e in evidence):
            errors.append("finding missing evidence")
            continue
        if finding.get("confidence") == "proven":
            if not any(str(e).startswith("pages/") and str(e).split("#", 1)[0] in {i.split("#", 1)[0] for i in inspected} for e in evidence):
                errors.append("proven finding must cite an inspected screenshot")
    return errors


def normalize_rule_results(result: dict) -> dict:
    """Combine repeated finding observations within one transition before strict validation."""
    if result.get("verdict") != "finding" or not result.get("findings"):
        return result
    rows = result.get("ruleResults") or []
    groups = {}
    for row in rows:
        groups.setdefault(row.get("ruleId"), []).append(row)
    if len(groups) == len(rows):
        return result

    normalized = []
    for rule_id, parts in groups.items():
        if len(parts) == 1:
            normalized.append(parts[0])
            continue
        # Never resolve conflicting judgements or let a valid row hide a malformed one.
        if any(p.get("status") != "finding" or not isinstance(p.get("observation"), str)
               or not p["observation"].strip() for p in parts):
            return result
        evidence = []
        for part in parts:
            refs = part.get("evidence", [])
            if not isinstance(refs, list) or not all(isinstance(x, str) and x.strip() for x in refs):
                return result
            evidence.extend(refs)
        # Each observation retains its own issueKey and evidence. The findings list
        # is independent and must never be grouped by ruleId.
        merged = {
            "ruleId": rule_id, "status": "finding",
            "observation": "\n".join(dict.fromkeys(p["observation"] for p in parts)),
            "evidence": list(dict.fromkeys(evidence)),
            "mergedObservations": parts,
        }
        normalized.append(merged)
    return dict(result, ruleResults=normalized)


def group_findings(findings: list[dict]) -> list[dict]:
    """Group only explicit matches within one transition. Keep legacy rows independent."""
    groups = {}
    for index, item in enumerate(findings):
        key = item["issueKey"].strip() if "issueKey" in item else index
        groups.setdefault(key, []).append(item)
    issues = []
    for key, rows in groups.items():
        if isinstance(key, int):
            issues.append(rows[0])
            continue
        # The first observation describes the main failure. Detailed observations
        # remain verbatim in transition-results, including their individual evidence.
        issue = dict(rows[0], issueKey=key)
        issue["ruleIds"] = list(dict.fromkeys(r["ruleId"] for r in rows))
        issue["observationCount"] = len(rows)
        issue["severity"] = min((r["severity"] for r in rows), key=SEVERITY.index)
        if any(r["confidence"] == "candidate" for r in rows):
            issue["confidence"] = "candidate"
        issue["evidence"] = list(dict.fromkeys(e for row in rows for e in row["evidence"]))
        issues.append(issue)
    return issues


def group_key(packet: dict) -> tuple:
    images = packet.get("imagesToInspect") or []
    page = packet.get("transition", {}).get("pageId")
    return (page, images[0]) if page and images else (packet.get("transitionId"), None)


def groups(entries: dict, directory: Path) -> list[tuple]:
    """Every batch group of the queue, reviewed or not, in a fixed order."""
    return list(dict.fromkeys(group_key(load_json(directory / f"{tid}.json")) for tid in sorted(entries)))


def parse_shard(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    index, _, count = text.partition("/")
    if not (index.isdigit() and count.isdigit()) or not int(index) < int(count):
        raise SystemExit("--shard must be <index>/<count> with index < count")
    return int(index), int(count)


def next_batch(entries: dict, directory: Path, size: int, shard: tuple[int, int] | None = None) -> list[dict]:
    """Select pending packets on one page with the same reference screenshot.

    With a shard, only the groups of that shard are served: several reviewers
    then work on one queue without ever being handed the same packet.
    """
    batch = []
    order = groups(entries, directory) if shard else []
    for tid in sorted(entries):
        if entries[tid].get("status") != "pending":
            continue
        packet = load_json(directory / f"{tid}.json")
        key = group_key(packet)
        if shard and order.index(key) % shard[1] != shard[0]:
            continue
        if not batch:
            group = key
        if group == key:
            batch.append(packet)
            if len(batch) == size:
                break
    return batch


def present_batch(packets: list[dict], compact: bool = False) -> dict:
    """Change only the queue display. Ledger, cache, validator and files use full packets."""
    images = list(dict.fromkeys(image for p in packets for image in p["imagesToInspect"]))
    normal = {"imagesToInspect": images, "packets": packets}
    if not compact or len(packets) < 2:
        return normal
    if len({group_key(p) for p in packets}) != 1:
        raise ValueError("cannot share instructions across reference pages")
    # Only invariant schema fields may be moved. In particular, never share
    # the description, observations, causes, actions or expected outcomes.
    rows = [dict(p) for p in packets]
    shared = {}
    for field in ("schemaVersion", "reviewRules", "requiredOutput", "reviewPriority"):
        if all(field in r for r in rows) and len({json.dumps(r[field]) for r in rows}) == 1:
            shared[field] = rows[0][field]
            for r in rows:
                del r[field]
    groups = {}
    for r in rows:
        if isinstance(r.get("instructions"), list):
            key = json.dumps(r["instructions"], ensure_ascii=False)
            groups.setdefault(key, []).append(r)
    instructions = []
    for group in groups.values():
        if len(group) < 2:
            continue
        instructions.append(dict(transitionIds=[r["transitionId"] for r in group],
                                 instructions=group[0]["instructions"]))
        for r in group:
            del r["instructions"]
    result = {"imagesToInspect": images, "packets": rows}
    if shared:
        result["sharedPacketFields"] = shared
    if instructions:
        result["instructionGroups"] = instructions
    return result


def accept(run, ledger_path, ledger, entries, packets, results):
    """Persist a fully validated batch, including when restored before workers start."""
    by_id = {p["transitionId"]:p for p in packets}
    grouped = {r["transitionId"]: group_findings(r.get("findings") or []) for r in results}
    findings_path = run / "ai-findings.json"
    existing = load_json(findings_path).get("findings", []) if findings_path.exists() else []
    existing = [f for f in existing if f.get("transitionId") not in by_id]
    for result in results:
        tid = result["transitionId"]
        packet = by_id[tid]
        for index, finding in enumerate(grouped[tid], start=1):
            existing.append({
                "id": f"AI-{tid}-{index:02d}",
                "transitionId": tid,
                "pageId": packet.get("transition", {}).get("pageId"),
                "ruleId": finding.get("ruleId"),
                **({k: finding[k] for k in ("issueKey", "ruleIds", "observationCount")} if "issueKey" in finding else {}),
                "severity": finding.get("severity"),
                "confidence": finding.get("confidence"),
                "title": finding.get("title"),
                "impact": finding.get("impact"),
                "recommendation": finding.get("recommendation"),
                "evidence": finding.get("evidence") or [],
                "status": "pending",
            })
        write_json(run / "transition-results" / f"{tid}.json", result)
        entries[tid] = {"transitionId": tid, "status": result["verdict"],
                        "findings": [f["id"] for f in existing if f.get("transitionId") == tid]}
    existing.sort(key=lambda f: f["id"])
    write_json(findings_path, {"findings": existing})
    ledger["entries"] = [entries[k] for k in sorted(entries)]
    write_json(ledger_path, ledger)

    reviewed = sum(1 for e in ledger["entries"] if e.get("status") != "pending")
    coverage = load_json(run / "coverage-report.json") if (run / "coverage-report.json").exists() else {"schemaVersion": 1}
    coverage["transitionCoverage"] = {"total": len(ledger["entries"]), "reviewed": reviewed}
    write_json(run / "coverage-report.json", coverage)
    metadata = run / "reuse-context.json"
    if metadata.exists():
        if not __package__:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from scripts.review_reuse import digest, signature
        ids = list(by_id)
        ordered = sorted(results, key=lambda r: ids.index(r["transitionId"]))
        receipt = {"ids": ids, "signature": signature(run, packets, load_json(metadata)), "results": digest(ordered)}
        write_json(run / "review-batches" / (ids[0] + ".json"), receipt)
    return reviewed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["list", "show", "submit", "next-batch", "submit-batch"])
    ap.add_argument("value", nargs="?", help="transition id or result file")
    ap.add_argument("--root", required=True)
    ap.add_argument("--size", type=int, default=4)
    ap.add_argument("--compact", action="store_true", help="share identical metadata in next-batch output only")
    ap.add_argument("--shard", help="<index>/<count>: serve only this share of the page groups (parallel reviewers)")
    ap.add_argument("--findings-only", action="store_true", help="answers are given only for rules that are not satisfied")
    ap.add_argument("--require-issue-key", action="store_true", help="reject observations without an explicit issueKey")
    args = ap.parse_args()
    if args.size < 1:
        ap.error("--size must be positive")
    root = require_root(args.root)
    run = root / "preview/run"
    packets_dir = run / "transition-packets"
    ledger_path = run / "transition-review-ledger.json"
    shard = parse_shard(args.shard)
    # Reviewers may run side by side: one of them at a time reads and changes the ledger and the findings.
    lock = (run / ".review-queue.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    ledger = load_json(ledger_path)
    entries = {e["transitionId"]: e for e in ledger.get("entries", [])}

    if args.action == "list":
        pending = sorted(tid for tid, e in entries.items() if e.get("status") == "pending")
        print("\n".join(pending))
        return 0

    if args.action == "next-batch":
        batch = next_batch(entries, packets_dir, args.size, shard)
        if batch:
            print(json.dumps(present_batch(batch, args.compact), ensure_ascii=False,
                             separators=(",", ":") if args.compact else None))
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
    raw = load_json(result_path)
    results = raw if args.action == "submit-batch" else [raw]
    if not isinstance(results, list) or not results or not all(isinstance(r, dict) for r in results):
        raise SystemExit("REJECT expected a non-empty list of results")
    ids = [r.get("transitionId") for r in results]
    if any(not isinstance(tid, str) or tid not in entries for tid in ids):
        raise SystemExit("REJECT unknown transition")
    if args.action == "submit-batch":
        packets = next_batch(entries, packets_dir, args.size, shard)
        if sorted(ids) != sorted(p["transitionId"] for p in packets):
            raise SystemExit("REJECT submit each pending transition of the next batch exactly once")
    else:
        packets = [load_json(packets_dir / f"{ids[0]}.json")]
    by_id = {p["transitionId"]: p for p in packets}
    # Validate the entire batch before changing findings, result files or the ledger.
    errors = []
    for index, result in enumerate(results):
        tid = result["transitionId"]
        try:
            result = normalize_rule_results(result)
            results[index] = result
            errors.extend(f"{tid} {err}" for err in validate(by_id[tid], result, require_issue_key=args.require_issue_key, findings_only=args.findings_only))
        except (AttributeError, TypeError, ValueError) as exc:
            errors.append(f"{tid} malformed result: {exc}")
    if errors:
        for err in errors:
            print(f"REJECT {err}", file=sys.stderr)
        return 1

    reviewed = accept(run, ledger_path, ledger, entries, packets, results)
    for tid in ids:
        print(f"accepted {tid} verdict={entries[tid]['status']} reviewed={reviewed}/{len(ledger['entries'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
