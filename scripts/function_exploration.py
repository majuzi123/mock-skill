"""Prepare bounded, same-route follow-ups and compare completed control pairs."""
from copy import deepcopy
from collections import Counter


def empty_search(base, late):
    """Change only B to an empty collection. Keep the same request and actual input checks."""
    case = deepcopy(base)
    steps = case["scenario"]["steps"]
    second = steps[1]
    second["respond"][0]["emptyResult"] = True
    # B should show neither marker before A is released, and remain empty afterwards.
    for step in steps[1:]:
        for check in step["checks"]:
            if "visible" in check:
                check["visible"] = False
    second["checks"].append(deepcopy(steps[2]["checks"][-1]))
    case["scenario"]["emptySearch"] = True
    case["why"] = ("迟到的 A 不能覆盖 B 的空结果" if late else "顺序查询，B 为空时应清除 A 的结果")
    return case


def pending_create(base, again):
    case = deepcopy(base)
    scenario = case["scenario"]
    scenario.pop("writeProbe")
    scenario["pendingCreate"] = True
    submit = next(a["editSubmit"] for a in case["actions"] if "editSubmit" in a)
    field = dict(selector=submit["anchor"], visible=True)
    write = scenario["steps"][1]
    api = write["respond"][0]["endpoint"]
    hold = dict(endpoint=api, pending=True)
    write.update(outcome="pending", respond=[dict(hold, required=True)],
                 checks=[dict(write["checks"][0], status="pending"), field])
    scenario["steps"].append(dict(function=write["function"], outcome="pending", respond=[hold],
                                  checks=[dict(request=api, count=0), field]))
    action = dict(submit["submit"], optional=True) if again else dict(wait=600)
    case["actions"].extend([dict(begin=2), action, dict(checkpoint=2)])
    case["why"] = "新增保存未返回时" + ("再次提交" if again else "等待") + "，不得重复写入"
    return case


def prepare(plans, by_route, limit, origins=None, *, guard_release=False):
    """Templates are not selected scenarios. The browser admits pairs after observing the parent."""
    from scripts.depth_budget import RISKS
    kinds = {p["id"]: p.get("kind") for p in plans}
    routes = {}
    for route, cases in by_route.items():
        triggers = []
        local = [c for c in cases if origins is None or origins.get(c["id"]) == "compiler"]
        create = [c for c in local if c["scenario"].get("writeProbe") == "create-ok"]
        indexed = {c["id"]: c for c in cases}
        for c in local:
            scenario = c["scenario"]
            control = indexed.get(scenario.get("budgetGroup"))
            if not control or control is c or control not in local:
                continue
            kind = kinds[c["id"]]
            if guard_release and kind == "double-submit" and len(scenario["steps"]) == 2:
                retry = [a for a in c["actions"] if a.get("optional") and a.get("click")]
                if len(retry) == 1:
                    # Keep the same form and the same two paths, changing only the
                    # completion time of one read observed on both initial runs.
                    token = "guard-" + c["id"]
                    delayed = deepcopy([control, c])
                    for i, case in enumerate(delayed):
                        case["id"] = f"feedback-{token}-{i}"
                        case["scenario"].update(budgetGroup=f"feedback-{token}-0", parent=c["id"],
                                                guardRelease=retry[0])
                        case["why"] = "后台读取在保存等待期间返回后，" + (
                            "再次点击不应重复发送写请求" if i else "等待时不应自动重复写入")
                    triggers.append(dict(signal="guard-release", token=token, control=control["id"],
                                         parent=c["id"], pair=delayed))
            if kind == "search-late" and (scenario.get("fixture") or {}).get("queryOnly"):
                pair = [empty_search(control, False), empty_search(c, True)]
                signal = "stale-search"
            elif kind == "double-submit" and len(scenario["steps"]) == 2 and len(create) == 1:
                pair = [pending_create(create[0], again) for again in (False, True)]
                signal = "repeat-write"
            else:
                continue
            for i, case in enumerate(pair):
                case["id"] = f"feedback-{c['id']}-{i}"
                case["scenario"]["budgetGroup"] = pair[0]["id"]
                case["scenario"]["parent"] = c["id"]
            triggers.append(dict(signal=signal, parent=c["id"], control=control["id"], pair=pair))
        routes[route] = dict(limit=limit, triggers=triggers, risks={k: RISKS.get(kinds[k], "other") for k in indexed})
    return routes


def include(routes, decisions, plans, by_route):
    """Expose exactly the variants actually activated, including in replay and path comparisons."""
    controls = {}
    for route, spec in routes.items():
        activated = set(decisions.get(route, {}).get("activated", []))
        for trigger in spec["triggers"]:
            token = trigger.get("token", trigger["parent"])
            if token not in activated:
                continue
            a, b = trigger["pair"]
            if trigger["signal"] == "guard-release":
                key = decisions[route]["releaseReads"][token]
                a, b = deepcopy([a, b])
                for case in (a, b):
                    case["scenario"]["delayedRead"] = key
            controls[b["id"]] = a["id"]
            for c in (a, b):
                by_route[route].append(c)
                plans.append(dict(id=c["id"], hypothesis=c["why"], kind=trigger["signal"] + (
                    "-control" if c is a else "-variant"), parent=trigger["parent"],
                    steps=[dict(function=p["function"], outcome=p["outcome"]) for p in c["scenario"]["steps"]]))
    return controls


def compare(rows, controls):
    """Compare user-visible observations and requests, keeping expected differences out of issue counts."""
    indexed = {r["id"]: r for r in rows}
    pairs = []
    for variant, control in controls.items():
        a, b = indexed.get(control), indexed.get(variant)
        if not a or not b or a["route"] != b["route"] or a["status"] != "pass" or b["status"] == "inconclusive":
            continue
        before, after = a["trace"]["checkpoints"], b["trace"]["checkpoints"]
        if not before or [p.get("function") for p in before] != [p.get("function") for p in after]:
            continue
        changes = []
        for i, (left, right) in enumerate(zip(before, after)):
            def evidence(row, step):
                events = [r for r in row["trace"].get("requests", []) if r.get("step") == i and r.get("via") == "mock"]
                sent = Counter(r["key"] for r in events)
                responses = [[r["key"], r.get("status"), r.get("deliveredAtStep", r.get("finishedAtStep"))] for r in events]
                ux = step.get("ux", {})
                return dict(requests=sent, responses=responses, messages=[m["text"] for m in step.get("messages", [])],
                            **{k: ux.get(k) for k in ("loading", "disabled", "cleared", "closed", "inline")})
            first, second = evidence(a, left), evidence(b, right)
            delta = {k: [first[k], second[k]] for k in first if first[k] != second[k]}
            failed = [c["check"] for c in right["checks"] if not c["ok"]]
            if delta or failed or left.get("hash") != right.get("hash"):
                changes.append(dict(step=i+1, delta=delta, failed=failed, images=[left.get("image"), right.get("image")]))
        pairs.append(dict(route=a["route"], control=control, variant=variant, verdict=b["status"],
                          changes=changes, parent=b.get("parent")))
    return pairs


def families(rows):
    """Group the same late search on empty and non-empty B. Keep distinct write operations separate."""
    by_id = {r["id"]: r for r in rows}
    groups = {}
    for row in rows:
        if row["status"] != "candidate":
            continue
        family = row["issueId"]
        parent = by_id.get(row.get("parent"))
        if (parent and parent.get("issueId") and row.get("emptySearch") and row["route"] == parent["route"]
                and row.get("searchTiming") == parent.get("searchTiming") == "reordered"):
            def stale(r):
                return {c["check"]["selector"] for c in r["failed"]
                        if c["check"].get("visible") is False and c["actual"] is True}
            if stale(row) & stale(parent):
                family = parent["issueId"]
        groups.setdefault(family, []).append(row["id"])
    return groups
