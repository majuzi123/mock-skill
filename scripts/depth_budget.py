"""Select executable rule scenarios without splitting timing controls."""
from collections import Counter, defaultdict
from itertools import zip_longest

# Checklist order breaks ties within a coverage round.
RISKS = {
    "create-ok": "create", "create-failure": "create",
    "delete-ok": "delete", "delete-cancel": "delete", "delete-failure": "delete",
    "ordered-read": "R01", "late-read": "R01",
    "load-ok": "R02", "load-failure": "R02", "load-pending": "R02",
    "single-submit": "R03", "double-submit": "R03",
    "target-row": "R05", "search-ordered": "R09", "search-late": "R09", "search-failure": "R09", "read-back": "R08",
    "retry": "R07", "edit-recovery": "R07", "shares": "R04",
    "cycle": "R06", "disables": "R06", "enables": "R06",
    "consistency": "R08", "affects": "R08",
}

# A timing or failure variant is only meaningful next to its control.
PAIRS = {"create": ("create-ok", "create-failure"), "delete": ("delete-ok", "delete-cancel", "delete-failure"),
         "R01": ("ordered-read", "late-read"), "R02": ("load-ok", "load-failure", "load-pending"),
         "R03": ("single-submit", "double-submit"), "R09": ("search-ordered", "search-late", "search-failure")}
CONTROLLED = {k for pair in PAIRS.values() for k in pair}


def select(plans, bindings, compiled, limit):
    """Use only graph evidence and compile results, never previous verdicts."""
    by_id = {p["id"]: p for p in plans}
    priority = list(dict.fromkeys(RISKS.values()))
    selected, skipped, decisions = {}, [], []
    for route, candidates in compiled.items():
        groups = defaultdict(list)
        for candidate in candidates:
            plan = by_id[candidate["id"]]
            functions = tuple(s["function"] for s in plan["steps"])
            pair = plan.get("kind") in CONTROLLED
            groups[(RISKS[plan["kind"]], functions) if pair else candidate["id"]].append(candidate)

        queues = {key: [] for key in [*priority, "other"]}
        for group in groups.values():
            first = by_id[group[0]["id"]]
            risk = RISKS.get(first.get("kind"), "other")
            if risk in PAIRS:
                group.sort(key=lambda c: PAIRS[risk].index(by_id[c["id"]]["kind"]))
            fids = list(dict.fromkeys(s["function"] for s in first["steps"]))
            confirmed = [fid for fid in fids if any(
                e.get("status") == "confirmed" and e.get("button") in bindings[fid].get("entries", [])
                for e in bindings[fid].get("edges", []))]
            decision = dict(route=route, risk=risk, ids=[c["id"] for c in group],
                            functions=fids, confirmedEntries=confirmed)
            if risk in PAIRS:
                kinds = Counter(by_id[c["id"]]["kind"] for c in group)
                if len(kinds) < 2 or PAIRS[risk][0] not in kinds or max(kinds.values()) > 1:
                    decision["reason"] = "incomplete control pair"
            queues[risk].append((group, decision))

        # One representative per category before adding more of the same kind.
        for queue in queues.values():
            queue.sort(key=lambda item: ("reason" in item[1], -len(item[1]["confirmedEntries"]),
                                         len(item[0][0]["scenario"]["steps"])))
        chosen = []
        ranked = [item for row in zip_longest(*queues.values()) for item in row if item]
        for index, (group, info) in enumerate(ranked):
            remaining = limit - len(chosen)
            # Don't trade an entire second controlled risk for a third read timing.
            if len(group) > 2 and index + 1 < len(ranked):
                _, decision = ranked[index + 1]
                if "reason" not in decision and decision["risk"] in PAIRS and remaining >= 4:
                    remaining -= 2
            if "reason" not in info and 2 <= remaining < len(group):
                # Preserve the control and as many variants as fit.
                info["excludedByBudget"] = info["ids"][remaining:]
                skipped.extend(dict(id=k, reason="budget") for k in info["excludedByBudget"])
                info["ids"] = info["ids"][:remaining]
                group = group[:remaining]
            if len(chosen) + len(group) > limit:
                info.setdefault("reason", "budget")
            if "reason" in info:
                skipped.extend(dict(id=c["id"], reason=info["reason"]) for c in group)
            else:
                for c in group:
                    c["scenario"]["budgetGroup"] = group[0]["id"]
                chosen.extend(group)
            info["selected"] = "reason" not in info
            decisions.append(info)
        if chosen:
            selected[route] = chosen
    return selected, skipped, decisions
