#!/usr/bin/env python3
"""Account for every proposal target from the model response to the rendered page."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, write_json  # noqa: E402


def as_targets(value) -> list[str]:
    if not isinstance(value, str):
        return []
    return list(dict.fromkeys(value.split()))


def skipped_reason(route_skipped, route: str, target: str) -> str | None:
    rows = route_skipped.get(route) or []
    for row in rows:
        if isinstance(row, dict) and row.get("target") == target:
            return str(row.get("reason") or "model-skipped").strip()
    return None


def id_variants(value, source: str | None = None) -> set[str]:
    """Return bare and namespaced forms explore.js can use for one candidate id."""
    if value is None:
        return set()
    text = str(value)
    variants = {text}
    if source and ":" not in text:
        variants.add(f"{source}:{text}")
    for prefix in ("llm:", "ext:"):
        if text.startswith(prefix):
            variants.add(text[len(prefix):])
    return variants


PROPOSAL_INVALID_CODES = {
    "selector-missing", "selector-hidden", "selector-invalid",
    "selector-ambiguous", "ambiguous-selector",
}
OPERATION_RESTRICTED_CODES = {
    "stable-disabled", "loading-mask", "dialog-occluded", "button-disappeared",
}


def _failure_status(code: str) -> str:
    if code in PROPOSAL_INVALID_CODES:
        return "proposal-invalid"
    if code in OPERATION_RESTRICTED_CODES:
        return "operation-restricted"
    return "action-failed"


def candidate_failure_info(cand: dict) -> dict | None:
    failures = cand.get("actionFailures") or []
    if failures:
        first = failures[0] if isinstance(failures[0], dict) else {}
        code = str(first.get("code") or first.get("kind") or "action-failed")
        detail = str(first.get("detail") or "").strip()
        status = _failure_status(code.lower())
        return {"status": status, "reason": f"{code}: {detail}".strip(": "),
                "code": code, "category": first.get("category"), "detail": detail}
    errors = cand.get("actionErrors") or []
    if errors:
        detail = str(errors[0])[:240]
        match = re.search(r"\[([a-z][a-z0-9-]+)\]", detail, re.I)
        code = match.group(1) if match else "action-error"
        return {"status": _failure_status(code.lower()), "reason": detail,
                "code": code, "category": None, "detail": detail}
    return None


def candidate_failure(cand: dict) -> tuple[str, str] | None:
    info = candidate_failure_info(cand)
    return (info["status"], info["reason"]) if info else None


STATUS_PRIORITY = {
    "content-hit": 100,
    "executed-not-hit": 50,
    "operation-restricted": 40,
    "action-failed": 35,
    "proposal-invalid": 30,
    "proposal-rejected": 25,
    "not-executed-budget": 20,
    "not-executed": 15,
    "model-skipped": 10,
    "no-proposal": 0,
}


def choose_status(outcomes: list[tuple[str, str | None]]) -> tuple[str, str | None]:
    if not outcomes:
        return "no-proposal", None
    status, _ = max(outcomes, key=lambda row: STATUS_PRIORITY.get(row[0], -1))
    details = [detail for outcome, detail in outcomes if outcome == status and detail]
    return status, details[0] if details else None


def supplement_priority(row: dict | None, target: str) -> tuple[int, int, str]:
    """Order fixable second-round work before targets the first round already called unreachable."""
    row = row or {}
    status = str(row.get("status") or "no-proposal")
    details = " ".join(
        str(value or "")
        for value in (
            row.get("reason"),
            *[item.get("reason") for item in row.get("candidateStatuses") or [] if isinstance(item, dict)],
        )
    ).lower()
    if status == "proposal-invalid" and any(word in details for word in ("ambiguous", "matched 2", "matched [2-9]")):
        rank = 0
    elif status == "executed-not-hit":
        rank = 1
    elif status == "action-failed":
        rank = 2
    elif status == "proposal-invalid":
        rank = 3
    elif status == "operation-restricted":
        rank = 4
    elif status in {"proposal-rejected", "not-executed", "not-executed-budget"}:
        rank = 5
    elif status in {"model-skipped", "no-proposal"}:
        rank = 6
    else:
        rank = 7
    number = int(re.search(r"\d+", str(target)).group()) if re.search(r"\d+", str(target)) else 10**9
    return rank, number, str(target)


def supplement_allowed_targets(remaining: dict[str, list[str]], ledger_rows: list[dict],
                                budget: int) -> dict[str, set[str]]:
    """Choose a bounded, route-fair second round, prioritizing failures that a new action can actually fix."""
    by_key = {(row.get("route"), row.get("target")): row for row in ledger_rows if isinstance(row, dict)}
    queues = {
        route: sorted(set(targets), key=lambda target: supplement_priority(by_key.get((route, target)), target))
        for route, targets in remaining.items() if targets
    }
    allowed: dict[str, set[str]] = {}
    cursor = {route: 0 for route in queues}
    while sum(len(values) for values in allowed.values()) < max(0, budget):
        progressed = False
        for route in sorted(queues):
            index = cursor[route]
            if index >= len(queues[route]):
                continue
            allowed.setdefault(route, set()).add(queues[route][index])
            cursor[route] += 1
            progressed = True
            if sum(len(values) for values in allowed.values()) >= max(0, budget):
                break
        if not progressed:
            break
    return allowed


def execution_shape(candidate: dict) -> str:
    """Identify the actual browser work while ignoring labels and target claims."""
    shape = {
        key: value for key, value in candidate.items()
        if key not in {"id", "source", "why", "target", "units", "expect", "kind"}
        and not str(key).startswith("_")
    }
    return json.dumps(shape, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def prepare_supplement(primary_doc: dict, extra_doc: dict, allowed_targets: dict[str, set[str]],
                       *, max_candidates: int) -> tuple[dict, dict]:
    """Bound and deduplicate a targeted second proposal round before rendering it."""
    seen: dict[str, set[str]] = defaultdict(set)
    for route, rows in (primary_doc or {}).items():
        for candidate in rows or []:
            if isinstance(candidate, dict):
                seen[route].add(execution_shape(candidate))

    output: dict[str, list[dict]] = defaultdict(list)
    rejected = []
    kept = 0
    for route, rows in (extra_doc or {}).items():
        allowed = allowed_targets.get(route, set())
        for index, candidate in enumerate(rows or [], 1):
            if not isinstance(candidate, dict):
                rejected.append({"route": route, "index": index, "reason": "not-an-object"})
                continue
            wanted = [target for target in as_targets(candidate.get("target")) if target in allowed]
            if not wanted:
                rejected.append({"route": route, "index": index, "id": candidate.get("id"), "reason": "outside-supplement-targets"})
                continue
            if kept >= max_candidates:
                rejected.append({"route": route, "index": index, "id": candidate.get("id"), "reason": "supplement-candidate-budget"})
                continue
            shape = execution_shape(candidate)
            if shape in seen[route]:
                rejected.append({"route": route, "index": index, "id": candidate.get("id"), "reason": "duplicate-execution"})
                continue
            raw_id = str(candidate.get("id") or f"supplement-{index}").strip()
            if raw_id.startswith("supp-"):
                raw_id = raw_id[5:]
            item = dict(candidate, id=f"supp-{raw_id}", source="llm", target=" ".join(wanted))
            output[route].append(item)
            seen[route].add(shape)
            kept += 1
    meta = {"kept": kept, "inputCandidates": sum(len(rows or []) for rows in (extra_doc or {}).values()),
            "rejected": rejected, "allowedTargets": {route: sorted(targets) for route, targets in allowed_targets.items()}}
    return dict(output), meta


def audit_many(targets_path: Path, candidates_paths: list[Path], skipped_paths: list[Path],
               report_paths: list[Path]) -> dict:
    targets_doc = load_json(targets_path) if targets_path.exists() else {}
    raw_doc: dict[str, list[dict]] = defaultdict(list)
    for path in candidates_paths:
        document = load_json(path) if path and path.exists() else {}
        for route, rows in (document or {}).items():
            raw_doc[route].extend(rows or [])
    skipped_doc: dict[str, list[dict]] = defaultdict(list)
    for path in skipped_paths:
        document = load_json(path) if path and path.exists() else {}
        for route, rows in (document or {}).items():
            skipped_doc[route].extend(rows or [])
    reports = []
    for path in report_paths:
        if path and path.exists():
            reports.extend(load_json(path) or [])

    raw_by_route: dict[str, list[dict]] = defaultdict(list)
    for route, rows in (raw_doc or {}).items():
        for index, row in enumerate(rows or []):
            if isinstance(row, dict):
                raw_by_route[route].append(dict(row, _index=index))

    report_rows = []
    report_by_id: dict[tuple[str, str], dict] = {}
    invalid_by_id: dict[tuple[str, str], str] = {}
    budget_ids: dict[str, set[str]] = defaultdict(set)
    for page in reports:
        route = page.get("route")
        for row in page.get("candidates") or []:
            report_rows.append((route, row))
            for key in id_variants(row.get("id"), row.get("source")):
                report_by_id.setdefault((route, key), row)
            for cid in row.get("mergedIds") or []:
                for key in id_variants(cid, row.get("source")):
                    report_by_id.setdefault((route, key), row)
        for row in page.get("invalid") or []:
            why = row.get("why") or "invalid candidate"
            for cid in [row.get("id"), *(row.get("mergedIds") or [])]:
                for key in id_variants(cid):
                    invalid_by_id.setdefault((route, key), why)
        for cid in page.get("skippedByBudget") or []:
            budget_ids[route].update(id_variants(cid))

    candidates_by_target: dict[tuple[str, str], list[dict]] = defaultdict(list)
    unknown_targets = []
    for route, rows in raw_by_route.items():
        for cand in rows:
            cid = cand.get("id") or f"missing-id-{cand.get('_index', 0) + 1}"
            cand["_auditId"] = cid
            wanted = as_targets(cand.get("target"))
            if not wanted:
                unknown_targets.append({"route": route, "candidate": cid, "reason": "missing target"})
            for target in wanted:
                candidates_by_target[(route, target)].append(cand)

    def lookup(index, route: str, cand: dict):
        cid = cand.get("_auditId")
        for key in id_variants(cid, cand.get("source") or "llm"):
            found = index.get((route, key))
            if found is not None:
                return found
        return None

    def in_budget(route: str, cand: dict) -> bool:
        return bool(id_variants(cand.get("_auditId"), cand.get("source") or "llm") & budget_ids.get(route, set()))

    def target_newly_visible(reported: dict, target: str) -> bool:
        new_units = {str(unit) for unit in (reported.get("units") or [])}
        if target in new_units:
            return True
        # Compatibility with reports that predate new-unit accounting.
        if not reported.get("units") and reported.get("targetReached") is True:
            wanted = as_targets(reported.get("target"))
            if len(wanted) == 1 and wanted[0] == target:
                return target in {str(unit) for unit in (reported.get("targetVisible") or [])}
        return False

    failures = []
    target_rows = []
    target_status = Counter()
    content_hits = set()
    target_hits = set()
    total_targets = 0
    for route, page in (targets_doc or {}).items():
        for item in page.get("targets") or []:
            target = item.get("target")
            if not target:
                continue
            total_targets += 1
            proposals = candidates_by_target.get((route, target), [])
            outcomes: list[tuple[str, str | None]] = []
            failure_details: list[dict | None] = []
            if not proposals:
                reason = skipped_reason(skipped_doc, route, target)
                if reason:
                    outcomes.append(("model-skipped", reason))
            else:
                for cand in proposals:
                    reported = lookup(report_by_id, route, cand)
                    invalid = lookup(invalid_by_id, route, cand)
                    failure_detail = candidate_failure_info(reported) if reported else None
                    failure = ((failure_detail["status"], failure_detail["reason"])
                               if failure_detail else None)
                    failure_details.append(failure_detail)
                    if reported and failure is None and target_newly_visible(reported, target):
                        outcomes.append(("content-hit", None))
                    elif invalid:
                        outcomes.append(("proposal-rejected", invalid))
                    elif failure:
                        outcomes.append(failure)
                    elif reported:
                        outcomes.append(("executed-not-hit", None))
                    elif in_budget(route, cand):
                        outcomes.append(("not-executed-budget", "skipped by time budget"))
                    else:
                        outcomes.append(("not-executed", "candidate missing from renderer report"))
            status, detail = choose_status(outcomes)
            if status == "content-hit":
                target_hits.add((route, target))
            target_status[status] += 1
            target_rows.append({
                "route": route, "target": target, "status": status,
                "reason": detail, "candidateIds": [c.get("id") for c in proposals],
                "candidateStatuses": [
                    {
                        "candidateId": cand.get("_auditId"), "status": state, "reason": why,
                        **{
                            key: value for key, value in (failure_detail or {}).items()
                            if key in {"code", "category", "detail"}
                        },
                    }
                    for cand, (state, why), failure_detail in zip(proposals, outcomes, failure_details)
                ],
                "targetReached": status == "content-hit",
            })
            if status not in {"content-hit", "no-proposal"}:
                failures.append({"route": route, "target": target, "stage": status, "reason": detail or status})

    executed = []
    candidate_errors = 0
    same_baseline = 0
    action_failure_kinds = Counter()
    raw_execution_ids = {
        (route, variant)
        for route, rows in raw_by_route.items()
        for cand in rows
        for variant in id_variants(cand.get("_auditId"), cand.get("source") or "llm")
    }
    for route, row in report_rows:
        row_ids = id_variants(row.get("id"), row.get("source"))
        row_ids.update(
            variant
            for cid in (row.get("mergedIds") or [])
            for variant in id_variants(cid, row.get("source"))
        )
        if row.get("source") != "llm" and not (row_ids & {key for r, key in raw_execution_ids if r == route}):
            continue
        executed.append((route, row))
        failure = candidate_failure(row)
        if failure:
            candidate_errors += 1
            action_failure_kinds[failure[0]] += 1
        if row.get("outcome") == "same-as-baseline":
            same_baseline += 1
        for unit in row.get("units") or []:
            content_hits.add((route, unit))
        if not row.get("units") and row.get("targetReached") is True:
            requested = set(as_targets(row.get("target")))
            for unit in row.get("targetVisible") or []:
                if unit in requested:
                    content_hits.add((route, unit))

    executed_ids = {(route, row.get("id")) for route, row in executed}
    new_states = set()
    for page in reports:
        route = page.get("route")
        for state in page.get("states") or []:
            if state.get("id") == "baseline":
                continue
            if any((route, cid) in executed_ids for cid in (state.get("from") or [])):
                new_states.add((route, state.get("id")))

    raw_count = sum(len(v) for v in raw_by_route.values())
    executed_count = len(executed)
    metrics = {
        "propose_targets": total_targets,
        "propose_candidates": raw_count,
        "propose_executed": executed_count,
        "propose_action_errors": candidate_errors,
        "propose_same_as_baseline": same_baseline,
        "propose_new_states": len(new_states),
        "propose_state_yield": round(len(new_states) / executed_count, 4) if executed_count else 0.0,
        "propose_content_hits": len(content_hits),
        "propose_target_hits": len(target_hits),
        "propose_target_status": dict(sorted(target_status.items())),
        "propose_skipped_by_reason": dict(sorted((key, value) for key, value in target_status.items() if key != "content-hit")),
        "propose_action_failure_kinds": dict(sorted(action_failure_kinds.items())),
    }
    return {
        "schemaVersion": 1,
        "metrics": metrics,
        "targets": target_rows,
        "failures": failures,
        "unknownTargets": unknown_targets,
        "contentHitIds": [f"{r}:{u}" for r, u in sorted(content_hits)],
    }


def audit(targets_path: Path, candidates_path: Path, skipped_path: Path, report_path: Path) -> dict:
    return audit_many(targets_path, [candidates_path], [skipped_path], [report_path])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--targets", required=True, type=Path)
    ap.add_argument("--candidates", required=True, type=Path)
    ap.add_argument("--skipped", required=True, type=Path)
    ap.add_argument("--report", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    result = audit(args.targets, args.candidates, args.skipped, args.report)
    write_json(args.out, result)
    print(json.dumps(result["metrics"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
