"""Targeted variations on a single page. Static controls stay separate from witnessed edges."""
import re

from scripts._lib import load_json

STALE = "older query replaced newer rows"
STUCK = "query stayed busy and retry was blocked after failure"
DRIFT = "automatic retry lost the query marker"
RESIDUE = "discarded draft visible after reopening"
REOPENED = "dismissed form reappeared after late failure"
INTERFERENCE = "background read unlocked a pending submit"
GUARD_KINDS = {"disabled", "loading-mask", "dialog", "disappeared", "hidden",
               "selector-missing", "selector-invalid", "ambiguous-selector",
               "page-navigated", "click-timeout", "action-failed"}
# Only states produced by the page while an operation is in flight count as
# operation restrictions. Broken selectors and click timeouts remain action
# failures rather than product-state evidence.
OPERATION_GUARD_KINDS = {"disabled", "loading-mask", "dialog", "disappeared"}
DRAFT_CLOSED = "late response closed a new draft"
DRAFT_CHANGED = "late response replaced a new draft"
DRAFT_IN_LIST = "unsaved draft appeared in table after late response"
TITLES = {
    DRAFT_CLOSED: "旧请求返回后，新草稿弹窗被关闭",
    DRAFT_CHANGED: "旧请求返回后，新草稿内容发生变化",
    DRAFT_IN_LIST: "旧请求返回后，未提交的新草稿出现在表格中",
    STALE: "旧查询的响应覆盖了新结果",
    STUCK: "查询失败后仍在加载，重试操作受限",
    DRIFT: "查询失败后自动重发，未携带原查询值",
    RESIDUE: "取消后重开表单仍显示已输入的标记",
    REOPENED: "取消后迟到的失败响应让原表单重新出现",
    INTERFERENCE: "后台读取结束后，等待中的表单可再次提交相同请求",
}


def enrich(graph, folder):
    blocks = folder / "3-checklist/blocks.json"
    if not blocks.exists():
        return
    route = graph["route"]
    buttons = load_json(blocks).get("pages", {}).get(route, {}).get("buttons", [])
    buttons = [b for b in buttons if not b.get("registryOnly") and b.get("action", {}).get("click")]
    recording = folder / "0-record/report.json"
    seeds = [s for page in (load_json(recording) if recording.exists() else [])
             if page["route"] == route and page.get("stable") for s in page["seeds"]
             if s.get("json") and s.get("status") == 200 and len(s.get("arrays", [])) == 1]
    roots = [e for e in graph["edges"] if not e["prefix"]]
    supplemental = []
    graph["supplemental"] = supplemental

    def add(b):
        item = dict(id=f"x{len(supplemental)+1}", action={"click": b["action"]["click"]},
                    source=f"{b['label']} {b.get('file', '')}:{b.get('line', '')}", batch="blocks")
        supplemental.append(item)
        return item

    queries = []
    for b in buttons:
        if not re.fullmatch(r"搜索|查询|search|query", re.sub(r"\s", "", b["label"]), re.I):
            continue
        edge = next((e for e in roots if e["action"]["click"] == b["action"]["click"]), None)
        # Static and dynamic observations must agree when both are available.
        observed = {k for k, ok in edge["requests"].items() if ok} if edge else set()
        apis = [api.partition(" ") for api in b.get("apis", [])]
        options = [s for s in seeds if s["key"].startswith(("GET /", "POST /"))
                   and (not observed or s["key"] in observed)
                   and (not apis or any(s["key"].startswith(m + " ") and path.startswith("/")
                                       and s["key"].endswith(path) for m, _, path in apis))]
        if len(options) != 1 or not (observed or apis):
            continue
        seed, = options
        if seed["key"].endswith(".json") and not apis:
            continue  # static file reload is not evidence of a server-side filter
        entry = edge or add(b)
        queries.append(dict(edge=entry["id"], endpoint=seed["key"], items=seed["arrays"][0]))
    graph["queries"] = queries

    dialogs = []
    for b in buttons:
        unit = b.get("inside")
        if not unit or b.get("apis") or not re.fullmatch(r"取消|关闭|cancel|close", re.sub(r"\s", "", b["label"]), re.I):
            continue
        entries = [e for e in roots if unit in e.get("units", []) and not e["requests"]]
        if not entries:
            continue
        # Prefer a different entry to the same dialog (edit -> add), and
        # avoid a quadratic product of equivalent buttons.
        first = next((e for e in entries if re.search(r'编辑|修改|\bedit\b', e["source"].split(" src/")[0], re.I)), entries[0])
        second = next((e for e in entries if e != first), first)
        dialogs.append(dict(unit=unit, open=first["id"], cancel=add(b)["id"], reopen=second["id"]))
    graph["dialogs"] = dialogs
    graph["backgroundReads"] = [s["key"] for s in seeds if s["key"].startswith("GET /")]


def variations(graph, proposals):
    extra = []
    for q in graph.get("queries", []):
        for mode in ("query-order", "query-retry"):
            extra.append(dict(path=[q["edge"]] * (3 if mode == "query-retry" else 2),
                              endpoint=q["endpoint"], mode=mode, relation="query",
                              items=q["items"], recorded=True))
    for dialog in graph.get("dialogs", []):
        extra.append(dict(path=[dialog["open"], dialog["cancel"], dialog["reopen"]],
                          endpoint=dialog["unit"], mode="reopen", relation="dialog", recorded=False))
        for p in proposals:
            if p["formSubmit"] and p["mode"] == "pending" and p["relation"] == "repeat" and p["path"][:-2] == [dialog["open"]]:
                extra.append(dict(p, path=p["path"][:-1] + [dialog["cancel"]], relation="interrupt",
                                  mode="cancel-late"))
    reads = graph.get("backgroundReads", [])
    if len(reads) == 1:
        for p in proposals:
            if p["mode"] == "pending" and p["relation"] == "repeat" and p["formSubmit"] and len(p["path"]) == 3:
                submit = next(e for e in graph["edges"] if e["id"] == p["path"][-1])
                if reads[0] not in submit["requests"] and True in submit["requests"].values():
                    extra.append(dict(p, background=reads[0]))
    return extra


def strategy(plan):
    if plan["relation"] == "model":
        return "LLM 多步对照"
    if plan.get("background"):
        return "并发干扰"
    if plan["relation"] == "interrupt":
        return "中断操作"
    return {"reopen": "状态残留", "query-order": "响应乱序", "query-retry": "失败恢复",
            "failure": "失败后操作", "late": "延迟响应"}.get(plan["mode"],
            "重复操作" if plan["relation"] == "repeat" else "等待时继续操作")


def specialized_case(plan, edges, arm):
    probe = arm == "probe"
    path = plan["path"]
    actions, steps = [], []

    def step(label, action, **spec):
        i = len(steps)
        actions.extend([{"begin": i}, action, {"checkpoint": i}])
        steps.append(dict(function=label, outcome=label, checks=[], respond=[], **spec))

    scenario = dict(transition=True, steps=steps)
    if plan["relation"] == "model":
        trigger = plan["trigger"] - 1
        scenario["pathProbe"] = True
        if plan.get("background"):
            scenario.update(delayedRead=plan["background"], repeatTransition=True,
                            guardRelease=dict(edges[path[trigger]]["action"], optional=True))
        for i, eid in enumerate(path):
            edge = edges[eid]
            action = edge["action"]
            if i > trigger and probe:
                action = dict(action, follow=True)
            step(eid, action)
            if i == trigger:
                reply = dict(endpoint=plan["endpoint"], required=True)
                if not probe:
                    reply["pending"] = True
                elif plan["mode"] == "late-error":
                    reply.update(hold="A", status=500)
                elif plan["recorded"]:
                    reply.update(hold="A", recorded=True)
                else:
                    reply.update(hold="A", submitEnvelope=True)
                steps[-1]["respond"].append(reply)
            # A later planned click can legitimately emit the same endpoint.
            # Attribute it to this step instead of letting it fall through as
            # generic background traffic or an unmatched request.
            seen = {r["endpoint"] for r in steps[-1]["respond"]}
            for observed in edge.get("requestLog", []):
                other = observed.get("key")
                if not other or other in seen:
                    continue
                seen.add(other)
                if other == plan["endpoint"]:
                    reply = dict(endpoint=other, required=True, **(dict(recorded=True) if observed.get("recorded")
                                  else dict(pending=True)))
                elif observed.get("recorded"):
                    reply = dict(endpoint=other, background=True, recorded=True)
                else:
                    reply = dict(endpoint=other, background=True, pending=True)
                steps[-1]["respond"].append(reply)
            if not edge.get("requestLog"):
                for other, seen_before in edge.get("requests", {}).items():
                    if other in seen:
                        continue
                    seen.add(other)
                    if other == plan["endpoint"]:
                        reply = dict(endpoint=other, required=True,
                                     **(dict(recorded=True) if seen_before else dict(pending=True)))
                    elif seen_before:
                        reply = dict(endpoint=other, background=True, recorded=True)
                    else:
                        reply = dict(endpoint=other, background=True, pending=True)
                    steps[-1]["respond"].append(reply)
            if i == trigger + 1 and plan.get("background"):
                steps[-1]["outcome"] = "pending"
        if plan["expect"] == "draft":
            step("draft", {"markDraft": True})
        step("release" if probe else "wait", dict(release="A") if probe else dict(wait=600))
        step("settle", dict(wait=1100))
    elif plan["relation"] == "interrupt":
        entry, submit, cancel = (edges[k]["action"] for k in path)
        scenario["interrupt"] = cancel["click"]
        step(path[0], entry)
        reply = dict(endpoint=plan["endpoint"], required=True)
        if probe:
            reply.update(hold="A", status=500)
        else:
            reply.update(pending=True)
        step(path[1], submit)
        steps[-1]["respond"].append(reply)
        step(path[2], dict(cancel, follow=True))
        step("release" if probe else "wait", dict(release="A") if probe else dict(wait=600))
    elif plan["relation"] == "dialog":
        scenario["draftProbe"] = True
        for i, eid in enumerate(path):
            action = edges[eid]["action"]
            if i == 1:
                action = dict(action, draft=probe)
            step(eid, action)
    else:
        mode = plan["mode"] if probe else "normal"
        scenario["queryProbe"] = dict(endpoint=plan["endpoint"], items=plan["items"])
        click = edges[path[0]]["action"]
        for i, label in enumerate(("A", "B")):
            step(label, dict(click, query=label, follow=i == 1), query=label,
                 hold=i == 0 and mode == "query-order", fail=i == 1 and mode == "query-retry")
        if mode == "query-retry":
            step("retry", dict(click, follow=True), query="B")
        elif mode == "query-order":
            step("release", dict(release="A"))
        else:
            step("wait", dict(wait=600))
    return dict(actions=actions, scenario=scenario)


def assess_special(plan, traces):
    points = {arm: t["checkpoints"] for arm, t in traces.items()}
    if plan["relation"] == "model":
        return assess_model(plan, traces, points)
    if plan["relation"] == "interrupt":
        return assess_interrupt(plan, traces, points)
    if any(len(cp) != 3 for cp in points.values()):
        return "inconclusive", "missing variation checkpoint"
    if plan["relation"] == "dialog":
        for arm, cp in points.items():
            if any(r["step"] >= 0 and not r.get("background") for r in traces[arm]["requests"]):
                return "inconclusive", "dialog has unisolated requests"
            if [p.get("dialog") for p in cp] != [True, False, True] or not cp[1].get("draftVerified"):
                return "inconclusive", "dialog lifecycle not verified"
            if cp[0].get("residue") is not False or cp[2].get("residue") is None:
                return "inconclusive", "draft marker not isolated"
        if points["control"][2]["residue"]:
            return "inconclusive", "draft marker present in control"
        if points["probe"][2]["residue"]:
            return "candidate", RESIDUE
        return "observed", "reopened without draft marker"

    def result(cp, label):
        return cp.get("input") == label and cp.get("rows") == [label]

    retry = plan["mode"] == "query-retry"
    for arm, t in traces.items():
        probe = arm == "probe"
        cp = points[arm]
        events = [e for e in t["requests"] if e["step"] >= 0 and not e.get("background")]
        if any(e["key"] != plan["endpoint"] or e.get("cancelled") or e.get("via") != "mock"
               or e["step"] > 2 for e in events):
            return "inconclusive", "unisolated query"
        a, b, last = ([e for e in events if e["step"] == i] for i in range(3))
        if len(a) != 1 or a[0].get("query") != "A" or cp[0].get("input") != "A" or a[0]["status"] != 200:
            return "inconclusive", "first query not verified"
        if probe and not retry:
            if a[0].get("deliveredAtStep") != 2 or a[0].get("finishedAtStep") != 2 or cp[0].get("rows") != []:
                return "inconclusive", "query order not verified"
        elif a[0].get("finishedAtStep") != 0 or not result(cp[0], "A"):
            return "inconclusive", "first result not verified"
        if not probe or not retry:
            if probe and not b and not last and confirmed_guard(cp[1]):
                    return "guarded", cp[1]["guard"].get("code") or cp[1]["guard"]["kind"]
            if (last or len(b) != 1 or b[0].get("query") != "B" or b[0]["status"] != 200 or
                    b[0].get("finishedAtStep") != 1 or not result(cp[1], "B")):
                return "inconclusive", "second result not verified"
            if not probe and not result(cp[2], "B"):
                return "inconclusive", "unstable query control"
            if probe and cp[2].get("input") == "B" and cp[2].get("rows") == ["A"]:
                return "candidate", STALE
            if probe and not result(cp[2], "B"):
                return "inconclusive", "unverified final query result"
        else:
            window = cp[1].get("retryWindow", {})
            if (not b or b[0].get("query") != "B" or cp[1].get("input") != "B" or
                    any(e["status"] != 500 or e.get("finishedAtStep") != 1 for e in b) or
                    window.get("attempts") != len(b) or window.get("quietMs", 0) < 1600):
                return "inconclusive", "query failure not settled"
            if not last and confirmed_guard(cp[2]):
                if (cp[0].get("busy") is False and cp[1].get("busy") and cp[2].get("busy")
                        and cp[2].get("input") == "B" and cp[2]["guard"]["kind"] != "dialog"):
                    return "candidate", STUCK
                return "guarded", cp[2]["guard"].get("code") or cp[2]["guard"]["kind"]
            if (len(last) != 1 or last[0].get("query") != "B" or last[0]["status"] != 200 or
                    last[0].get("finishedAtStep") != 2 or not result(cp[2], "B")):
                return "inconclusive", "retry result not verified"
            if any(e.get("query") == "other" for e in b[1:]):
                return "candidate", DRIFT
    return "observed", "query comparison verified"


def assess_model(plan, traces, points):
    draft = plan["expect"] == "draft"
    trigger = plan["trigger"] - 1
    release = len(plan["path"]) + int(draft)
    expected_targets = int(plan.get("targetOccurrences", 1) or 1)
    expected_by_step = {trigger: expected_targets}
    for row in plan.get("targetCounts", []):
        expected_by_step[int(row["step"]) - 1] = int(row["expected"])
    expected_by_step[trigger] = expected_targets
    operation_guard = None
    for arm, trace in traces.items():
        cp = points[arm]
        if len(cp) != release + 2:
            return "inconclusive", "incomplete model path"
        guards = [(index, point["guard"]) for index, point in enumerate(cp, 1) if point.get("guard")]
        for index, guard in guards:
            if (arm != "probe" or index <= trigger + 1 or guard.get("kind") not in OPERATION_GUARD_KINDS
                    or guard.get("confirmedMs", 0) < 600 or not cp[index - 1].get("image")):
                return "inconclusive", f"{arm}: unverified operation guard"
            code = guard.get("code") or guard["kind"]
            if operation_guard and operation_guard != code:
                return "inconclusive", "inconsistent operation guards"
            operation_guard = code
        if any(not cp[i-1].get("dialog") or cp[i].get("dialog") is not False for i in plan["cancellations"]):
            return "inconclusive", "dialog dismissal not verified"
        if plan.get("background"):
            reads = [r for r in trace["requests"] if r["key"] == plan["background"]]
            if (len(reads) != 1 or not reads[0].get("releasedUnderMask") or reads[0]["step"] != -1
                    or reads[0].get("finishedAtStep") != trigger+1 or reads[0].get("cancelled")):
                return "inconclusive", "background read not verified"
        events = [r for r in trace["requests"] if r["step"] >= 0]
        endpoint_events = [r for r in events if r["key"] == plan["endpoint"]]
        for event in endpoint_events:
            if event.get("background"):
                return ("inconclusive",
                        f"{arm}: target endpoint treated as background ({plan['endpoint']} "
                        f"at step {event['step'] + 1})")
        by_step = {}
        for event in endpoint_events:
            by_step.setdefault(event["step"], []).append(event)
        for index, expected in expected_by_step.items():
            observed = by_step.get(index, [])
            if len(observed) != expected:
                kind = "trigger count" if index == trigger else "request count"
                return ("inconclusive",
                        f"{arm}: target {kind} mismatch for {plan['endpoint']} at step {index + 1} "
                        f"(expected {expected}, observed {len(observed)})")
        for index, observed in by_step.items():
            if index not in expected_by_step and observed:
                return ("inconclusive",
                        f"{arm}: target request count mismatch for {plan['endpoint']} at step {index + 1} "
                        f"(expected 0, observed {len(observed)})")
        target = by_step.get(trigger, [])
        attributed = [event for index, observed in by_step.items() if index != trigger for event in observed]
        for event in target:
            if event.get("cancelled") or event.get("via") != "mock":
                return "inconclusive", f"{arm}: target request unverified at step {trigger + 1}"
            if arm == "control":
                if event["status"] != "pending" or "finishedAtStep" in event:
                    return "inconclusive", "control did not remain pending"
            elif (event.get("deliveredAtStep") != release or event.get("finishedAtStep") != release or
                  (event["status"] != 500 if plan["mode"] == "late-error" else
                   not isinstance(event["status"], int) or not 200 <= event["status"] < 300)):
                return "inconclusive", "old response timing not verified"
        for event in attributed:
            if event.get("cancelled") or event.get("via") != "mock":
                return ("inconclusive",
                        f"{arm}: repeated target unverified ({plan['endpoint']} at step {event['step'] + 1})")
            if event.get("status") != "pending" and (
                    not isinstance(event.get("status"), int) or not 200 <= event["status"] < 300):
                return ("inconclusive",
                        f"{arm}: repeated target response unverified ({plan['endpoint']} "
                        f"at step {event['step'] + 1})")
        target_ids = {id(event) for event in target + attributed}
        for event in events:
            if id(event) in target_ids:
                continue
            if event.get("cancelled"):
                return ("inconclusive",
                        f"{arm}: unrelated request cancelled ({event.get('key')} at step {event['step'] + 1})")
            if not event.get("background"):
                return ("inconclusive",
                        f"{arm}: unverified request sequence ({event.get('key')} at step {event['step'] + 1})")
            if event.get("via") == "seed":
                if not isinstance(event.get("status"), int) or "finishedAtStep" not in event:
                    return ("inconclusive",
                            f"{arm}: background replay incomplete ({event.get('key')} at step {event['step'] + 1})")
            elif event.get("via") != "background-pending" or event.get("status") != "pending":
                return ("inconclusive",
                        f"{arm}: background request unrecorded ({event.get('key')} at step {event['step'] + 1})")
        if draft:
            before = cp[release-1]
            if (not before.get("draftVerified") or not before.get("residue") or
                    not before.get("dialog") or before.get("draftInTable") is not False or
                    cp[release-2].get("residue") is not False or
                    any(r["step"] == release-1 for r in events)):
                return "inconclusive", "draft not isolated"
            if arm == "control" and any(not c.get("residue") or c.get("draftInTable") for c in cp[-2:]):
                return "inconclusive", "unstable draft control"
    if draft:
        last = points["probe"][-1]
        if last.get("draftInTable"):
            return "candidate", DRAFT_IN_LIST
        if last.get("dialog") is False:
            return "candidate", DRAFT_CLOSED
        if last.get("residue") is False:
            return "candidate", DRAFT_CHANGED
        if not last.get("residue"):
            return "inconclusive", "draft field not observed"
    if operation_guard:
        return "guarded", operation_guard
    return "observed", "model sequence replayed, compare evidence"


def assess_interrupt(plan, traces, points):
    guards = []
    for arm, cp in points.items():
        events = [r for r in traces[arm]["requests"] if r["step"] >= 0 and not r.get("background")]
        if len(cp) != 4 or len(events) != 1:
            return "inconclusive", "interruption not isolated"
        event, = events
        if (event["key"] != plan["endpoint"] or event["step"] != 1 or event.get("cancelled")
                or event.get("via") != "mock" or not cp[1].get("dialog")):
            return "inconclusive", "submit not verified"
        if arm == "control":
            if event["status"] != "pending" or "finishedAtStep" in event:
                return "inconclusive", "control did not remain pending"
        elif event["status"] != 500 or event.get("deliveredAtStep") != 3 or event.get("finishedAtStep") != 3:
            return "inconclusive", "late failure not verified"
        if confirmed_guard(cp[2]):
            guards.append(cp[2]["guard"].get("code") or cp[2]["guard"]["kind"])
        elif cp[2].get("dialog") is not False:
            return "inconclusive", "dialog dismissal not verified"
    if guards:
        if len(guards) == 2 and guards[0] == guards[1]:
            return "guarded", guards[0]
        return "inconclusive", "inconsistent cancellation guards"
    if points["control"][3].get("dialog") is not False:
        return "inconclusive", "dialog reopened without response"
    if points["probe"][3].get("dialog") and points["probe"][3].get("sameCancel"):
        return "candidate", REOPENED
    return "observed", "dialog dismissed before late failure"


def confirmed_guard(cp):
    guard = cp.get("guard", {})
    return (guard.get("kind") in OPERATION_GUARD_KINDS and
            guard.get("confirmedMs", 0) >= 600 and cp.get("image"))
