from argparse import Namespace
from copy import deepcopy

import pytest

from scripts._lib import load_json, write_json
from scripts.state_sequences import assess, compile_cases, experiments, graph_from_run, run

KEY = "POST /api/submit"
READ = "GET /api/items"


def archive(folder, base="http://localhost", route="/page"):
    url = base + route
    write_json(folder / "config.explore.json", dict(base=base, pages=[route], settle=300))
    paths, rows, states = [], [], []

    def add(name, buttons, state, key=None):
        actions = [dict(click="#" + selector) for selector in buttons.split()]
        paths.append(dict(id=name, actions=actions, source="click"))
        source = "click:" + name
        rows.append(dict(id=source, outcome="new:" + state, actionErrors=[]))
        states.append(dict(id=state, finalUrl=url))
        if key:
            rows.append(dict(id=name + "-500", controlId=source,
                             followup=dict(key=key, step=len(actions), recorded=key == READ, applied=True)))

    add("alpha", "a", "one", READ)
    add("beta", "a b", "two", KEY)
    add("gamma", "c", "three", READ)
    write_json(folder / "3-checklist/clicks.json", {route: paths})
    write_json(folder / "5-render/clicks/report.json",
               [dict(route=route, url=url, finalUrl=url, stable=True, states=states, candidates=rows)])


def test_sequences_derive_neighbors_from_observed_edges(tmp_path):
    archive(tmp_path)
    graph = graph_from_run(tmp_path)
    plans = experiments(graph)
    cases = compile_cases(graph, plans)
    assert {p["relation"] for p in plans} == {"repeat", "peer", "next"}
    assert len({p["control"] for p in plans}) < len(plans)
    pending = next(p for p in plans if p["mode"] == "pending")
    probe = next(c for c in cases if c["id"] == pending["probe"])
    assert [a["click"] for a in probe["actions"] if "click" in a] == ["#a", "#b", "#b"]
    for p in plans:
        if p["relation"] == "next":
            assert p["path"] == ["e1", "e3"]
    # A recorded redirect invalidates the entire child path. Unknown steps
    # must not be attributed to the last action.
    report = tmp_path / "5-render/clicks/report.json"
    page, = load_json(report)
    page["states"][0]["finalUrl"] += "#/other"
    page["candidates"][-1]["followup"]["step"] = 0
    write_json(report, [page])
    graph = graph_from_run(tmp_path)
    assert not experiments(graph)
    assert graph["excluded"] == {"unknown-or-left-page": 1, "missing-prefix": 1}


def test_single_page_and_fresh_outputs(tmp_path):
    archive(tmp_path)
    args = Namespace(from_run=tmp_path, out=tmp_path / "new", limit=1, jobs=1, stage="plan")
    run(args)
    assert len(load_json(args.out / "pairs.json")) == 1
    with pytest.raises(FileExistsError):
        run(args)
    write_json(tmp_path / "config.explore.json", dict(pages=["/a", "/b"]))
    with pytest.raises(ValueError, match="single page"):
        graph_from_run(tmp_path)


def test_evidence_requires_clean_control_and_matching_payload():
    plan = dict(control="a", probe="b", path=["e1", "e1"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=True)
    first = dict(via="mock", step=0, key=KEY, status="pending")
    second = dict(first, step=1, repeatedPending=True)
    control = dict(trace=dict(requests=[first], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    probe["trace"]["requests"].append(second)
    rows = {"transition:a": control, "transition:b": probe}
    assert assess(plan, rows, False)[0] == "inconclusive"
    assert assess(plan, rows, True)[0] == "candidate"
    assert assess(dict(plan, formSubmit=False), rows, True)[0] == "observed"
    second.pop("repeatedPending")
    assert assess(plan, rows, True)[0] == "observed"
    control["trace"]["requests"].append(second)
    assert assess(plan, rows, True)[0] == "inconclusive"


def test_plain_assess_rejects_target_request_at_an_extra_background_step():
    plan = dict(control="a", probe="b", path=["e1", "e1"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=False,
                targetOccurrences=1, followupOccurrences=1)
    first = dict(via="mock", step=0, key=KEY, status="pending")
    control = dict(trace=dict(requests=[first], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    probe["trace"]["requests"].append(dict(key=KEY, step=2, via="background-pending",
                                           status="pending", background=True))
    status, reason = assess(plan, {"transition:a": control, "transition:b": probe}, True)
    assert status == "inconclusive"
    assert reason == f"probe: target request count mismatch for {KEY} at step 3 (expected 0, observed 1)"


def test_plain_assess_keeps_planned_followup_and_unrelated_background_compatible():
    plan = dict(control="a", probe="b", path=["e1", "e1"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=False,
                targetOccurrences=1, followupOccurrences=1)
    first = dict(via="mock", step=0, key=KEY, status="pending")
    background = dict(key=READ, step=0, via="background-pending", status="pending", background=True)
    startup = dict(key=KEY, step=-1, via="seed", status=200, background=True, finishedAtStep=-1)
    repeated = dict(key=KEY, step=1, via="mock", status="pending", repeatedPending=True)
    control = dict(trace=dict(requests=[startup, first, background], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    probe["trace"]["requests"].append(repeated)
    assert assess(plan, {"transition:a": control, "transition:b": probe}, True) == (
        "observed", "repeat without form evidence")


def test_plain_assess_rejects_target_followup_labelled_as_background():
    plan = dict(control="a", probe="b", path=["e1", "e1"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=False,
                targetOccurrences=1, followupOccurrences=1)
    first = dict(via="mock", step=0, key=KEY, status="pending")
    control = dict(trace=dict(requests=[first], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    probe["trace"]["requests"].append(dict(key=KEY, step=1, via="background-pending",
                                           status="pending", background=True))
    status, reason = assess(plan, {"transition:a": control, "transition:b": probe}, True)
    assert status == "inconclusive"
    assert reason == f"probe: target endpoint treated as background ({KEY} at step 2)"


def test_late_requires_observed_order_and_no_cancellation():
    plan = dict(control="a", probe="b", path=["e1", "e2"], mode="late",
                relation="peer", recorded=True, endpoint=READ)
    first = dict(via="mock", step=0, key=READ, status=200, finishedAtStep=0)
    second = dict(first, step=1, finishedAtStep=1, via="seed")
    control = dict(trace=dict(requests=[first, second], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    probe["trace"]["checkpoints"].append({})
    held = probe["trace"]["requests"][0]
    rows = {"transition:a": control, "transition:b": probe}
    assert assess(plan, rows, True)[0] == "inconclusive"
    held.update(deliveredAtStep=2, finishedAtStep=2)
    assert assess(plan, rows, True)[0] == "observed"
    held["cancelled"] = True
    assert assess(plan, rows, True)[0] == "inconclusive"


def test_group_retains_both_entry_points(tmp_path):
    from scripts.state_sequences import summarize

    first = dict(via="mock", step=1, key=KEY, status="pending")
    second = dict(first, step=2, repeatedPending=True)
    rows, pairs, edges = [], [], []
    for i in ("1", "2"):
        edges.append(dict(id=i, source="open" + i, action={"click": "#submit"}))
        pairs.append(dict(control="c"+i, probe="p"+i, path=["open"+i, i, i], mode="pending",
                          relation="repeat", recorded=False, endpoint=KEY, formSubmit=True))
        for name, requests in [("c"+i, [first]), ("p"+i, [first, second])]:
            rows.append(dict(id="transition:" + name, trace=dict(requests=requests, blocked=[], unused=[],
                             checkpoints=[{"image": f"{name}-{j}.png"} for j in range(3)])))
    images = tmp_path / "render/x"
    images.mkdir(parents=True)
    for row in rows:
        for cp in row["trace"]["checkpoints"]:
            (images / cp["image"]).write_bytes(b"test image")
    summarize(tmp_path, dict(route="/x", edges=edges), pairs, 1, dict(candidates=rows, stable=True))
    data = load_json(tmp_path / "results.json")
    assert data["counts"] == {"candidate": 2}
    group, = data["reviewGroups"]
    assert group["probes"] == ["p1", "p2"]
    report = (tmp_path / "REPORT.md").read_text()
    assert "render/x/p1-2.png" in report and "render/x/p2-2.png" in report
    (images / "c1-0.png").unlink()
    summarize(tmp_path, dict(route="/x", edges=edges), pairs, 1, dict(candidates=rows, stable=True))
    data = load_json(tmp_path / "results.json")
    assert data["evidence"] == {"selected": 2, "completed": 1, "reviewable": 1}
    assert data["pairs"][0]["reason"] == "control: missing step image"


def test_new_success_notice_requires_isolated_action_and_quiet_control():
    from scripts.state_sequences import LOCAL_SUCCESS

    plan = dict(control="a", probe="b", path=["e1", "e2"], mode="failure",
                relation="next", recorded=False, endpoint=READ)
    event = dict(via="mock", step=0, key=READ, status=500, finishedAtStep=0)
    window = dict(attempts=1, quietMs=1600)
    control = dict(trace=dict(requests=[event], checkpoints=[dict(retryWindow=window), {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    rows = {"transition:a": control, "transition:b": probe}
    message = {"text": "修改成功"}
    probe["trace"]["checkpoints"][1]["messages"] = [message]
    assert assess(plan, rows, True) == ("candidate", LOCAL_SUCCESS)
    probe["trace"]["checkpoints"][0].clear()
    assert assess(plan, rows, True)[0] == "inconclusive"
    probe["trace"]["checkpoints"][0]["retryWindow"] = window
    control["trace"]["checkpoints"][1]["messages"] = [message]
    assert assess(plan, rows, True)[0] == "observed"
    control["trace"]["checkpoints"][1].clear()
    probe["trace"]["requests"].append(dict(key=KEY, step=1))
    assert assess(plan, rows, True)[0] == "observed"


def test_guard_does_not_hide_an_unmatched_request():
    plan = dict(control="a", probe="b", path=["e1", "e1"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=True)
    first = dict(via="mock", step=0, key=KEY, status="pending")
    control = dict(trace=dict(requests=[first], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    rows = {"transition:a": control, "transition:b": probe}
    mark = probe["trace"]["checkpoints"][1]
    mark.update(image="second.png", guard=dict(kind="disabled", confirmedMs=600))
    assert assess(plan, rows, True) == ("guarded", "disabled")
    mark["guard"]["confirmedMs"] = 100
    assert assess(plan, rows, True)[0] == "inconclusive"
    mark["guard"]["confirmedMs"] = 600
    probe["trace"]["requests"].append(dict(first, step=1))
    assert assess(plan, rows, True)[0] == "inconclusive"
    probe["trace"]["requests"][-1]["key"] = READ
    assert assess(plan, rows, True)[0] == "inconclusive"


def test_multiple_failures_require_serial_identity_and_quiet_window():
    plan = dict(control="a", probe="b", path=["e1", "e2"], relation="next",
                endpoint=READ, mode="failure", recorded=False)
    first = dict(via="mock", step=0, key=READ, status=500, finishedAtStep=0)
    retry = dict(first, serialRetry=True)
    window = dict(attempts=2, quietMs=1600)
    row = dict(trace=dict(requests=[first, retry], checkpoints=[dict(retryWindow=window), {}],
                          blocked=[], unused=[]))
    rows = {"transition:a": row, "transition:b": deepcopy(row)}
    assert assess(plan, rows, True)[0] == "observed"
    for change in (dict(attempts=3), dict(quietMs=1000)):
        old = window.copy()
        window.update(change)
        assert assess(plan, rows, True)[0] == "inconclusive"
        window.update(old)
    retry.pop("serialRetry")
    assert assess(plan, rows, True)[0] == "inconclusive"


def test_incomplete_action_reports_missing_background_request_and_plan_precondition():
    from scripts.state_sequences import inconclusive_category

    plan = dict(control="a", probe="b", path=["e1", "e2"], mode="late",
                relation="next", recorded=True, endpoint=READ)
    pending = dict(key="GET /api/options", step=0, via="background-pending",
                   status="pending", background=True)
    failed = dict(
        trace=dict(requests=[pending], checkpoints=[{}], blocked=[], unused=[]),
        actionErrors=["selector hidden"],
        actionFailures=[dict(code="selector-hidden", category="action-failure",
                             detail="selector matched 1 hidden elements: #confirm", step=1)],
    )
    status, reason = assess(plan, {"transition:a": failed, "transition:b": failed}, True)
    assert status == "inconclusive"
    assert reason == ("control: background request has no recorded response: GET /api/options "
                      "at step 1; target control was not reached")
    assert inconclusive_category(reason) == "background_or_target_not_recorded"

    dialog = dict(plan, relation="dialog", path=["e1", "x1", "e1"])
    missing_field = dict(
        trace=dict(requests=[], checkpoints=[{}], blocked=[], unused=[]),
        actionErrors=["missing dialog text field"],
        actionFailures=[dict(code="operation-restricted", category="action-failure",
                             detail="Error: missing dialog text field", step=1)],
    )
    status, reason = assess(dialog, {"transition:a": missing_field, "transition:b": missing_field}, True)
    assert status == "inconclusive"
    assert reason == "control: plan precondition unavailable: [operation-restricted] Error: missing dialog text field at step 2"
    assert inconclusive_category(reason) == "plan_precondition"


def test_time_budget_preserves_control_and_reports_early_timeout(tmp_path, monkeypatch):
    archive(tmp_path)
    out = tmp_path / "bounded"
    args = Namespace(from_run=tmp_path, out=out, stage="run", limit=0, jobs=2, depth_seconds=1, node_modules=None)

    def expired(argv, **kwargs):
        assert "--depth-seconds" in argv and "--overlap-transitions" not in argv
        cases = load_json(out / "candidates.json")["/page"]
        groups = {c["id"]: c["scenario"]["budgetGroup"] for c in cases}
        for p in load_json(out / "pairs.json"):
            assert groups[p["control"]] == groups[p["probe"]] == p["control"]
        write_json(out / "render/report.json", [])
        write_json(out / "render/performance.json", dict(skippedByBudget={"/page": list(groups)}))

    monkeypatch.setattr("scripts.state_sequences.subprocess.run", expired)
    run(args)
    result = load_json(out / "results.json")
    assert result["counts"] == {"skipped": len(result["pairs"])}
    args.depth_seconds = 0
    with pytest.raises(ValueError, match="depth-seconds"):
        run(args)


def test_missed_injection_requires_confirmed_control_submit_at_exact_step(tmp_path):
    archive(tmp_path)
    path = tmp_path / "5-render/clicks/report.json"
    page, = load_json(path)
    rows = {r["id"]: r for r in page["candidates"]}
    original = rows["click:beta"]
    replay = rows["beta-500"]
    replay["followup"]["applied"] = False
    replay["actionErrors"] = ["target request absent at action 2"]

    def edge():
        write_json(path, [page])
        return next(e for e in graph_from_run(tmp_path)["edges"] if e["source"] == "click:beta")

    assert not edge()["requests"]
    original["commitEvidence"] = dict(fields=2, success=True, mockedWrites=[KEY])
    assert edge()["controlOnly"] == KEY and edge()["requests"] == {KEY: False}
    original["commitEvidence"]["mockedWrites"].append("POST /api/other")
    assert not edge()["requests"]
    original["commitEvidence"]["mockedWrites"].pop()
    replay["followup"]["step"] = 1
    replay["actionErrors"] = ["target request absent at action 1"]
    assert not edge()["requests"]
    replay["followup"]["step"] = 2
    replay["actionErrors"] = ["click timed out"]
    assert not edge()["requests"]


def test_static_query_requires_single_recorded_list_and_separate_origin(tmp_path):
    archive(tmp_path)
    button = dict(label="搜索", action={"click": "#search"}, apis=["GET /items"])
    write_json(tmp_path / "3-checklist/blocks.json", dict(pages={"/page": dict(buttons=[button])}))
    seed = dict(key=READ, status=200, json=True, arrays=["data"])
    file = tmp_path / "0-record/report.json"
    page = dict(stable=True, route="/page", seeds=[seed, dict(seed, key="GET /other/items")])
    write_json(file, [page])
    assert not graph_from_run(tmp_path)["queries"]
    page["seeds"].pop()
    write_json(file, [page])
    graph = graph_from_run(tmp_path)
    assert len(graph["edges"]) == 3 and graph["queries"][0]["edge"] == "x1"
    plans = [p for p in experiments(graph) if p["relation"] == "query"]
    assert len(compile_cases(graph, plans)) == 3
    assert plans[0]["control"] == plans[1]["control"]
    assert plans[0]["probe"] != plans[1]["probe"]


def test_query_does_not_confuse_reordering_with_old_rows_or_cancellation():
    from scripts.transition_probes import STALE

    plan = dict(control="a", probe="b", relation="query", mode="query-order", endpoint=READ, path=["a", "a"])
    first = dict(key=READ, via="mock", status=200, step=0, query="A", finishedAtStep=0)
    second = dict(first, step=1, query="B", finishedAtStep=1)
    cp = [dict(input=v, rows=[v]) for v in "ABB"]
    control = dict(trace=dict(requests=[first, second], checkpoints=cp, unused=[], blocked=[]))
    probe = deepcopy(control)
    trace = probe["trace"]
    points = trace["checkpoints"]
    points[0]["rows"] = []
    late = trace["requests"][0]
    late.update(finishedAtStep=2, deliveredAtStep=2)
    rows = {"transition:a": control, "transition:b": probe}
    assert assess(plan, rows, True)[0] == "observed"
    points[2]["rows"] = ["A"]
    assert assess(plan, rows, True) == ("candidate", STALE)
    for change in (dict(finishedAtStep=1), dict(cancelled=True), dict(query="other")):
        trace["requests"][0] = dict(late, **change)
        assert assess(plan, rows, True)[0] == "inconclusive"
    trace["requests"][0] = late
    points[2]["input"] = "A"
    assert assess(plan, rows, True)[0] == "inconclusive"
    points[2]["input"] = "B"
    cp[2]["rows"] = ["A"]
    assert assess(plan, rows, True)[0] == "inconclusive"


def test_concurrency_requires_independent_read_finishing_under_mask():
    from scripts.transition_probes import INTERFERENCE

    plan = dict(control="a", probe="b", path=["open", "submit", "submit"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=True, background=READ)
    read = dict(via="seed", step=-1, key=READ, status=200, releasedUnderMask=True, finishedAtStep=2)
    first = dict(via="mock", step=1, key=KEY, status="pending")
    second = dict(first, step=2, repeatedPending=True)
    control = dict(trace=dict(requests=[read, first], checkpoints=[{}, {}, {}], blocked=[], unused=[]))
    probe = deepcopy(control)
    probe["trace"]["requests"].append(second)
    rows = {"transition:a": control, "transition:b": probe}
    assert assess(plan, rows, True) == ("candidate", INTERFERENCE)
    for change in (dict(finishedAtStep=1), dict(releasedUnderMask=False), dict(cancelled=True)):
        probe["trace"]["requests"][0] = dict(read, **change)
        assert assess(plan, rows, True)[0] == "inconclusive"


def test_failed_query_blocked_retry_is_reviewable_but_not_completed(tmp_path):
    from scripts.state_sequences import summarize
    from scripts.transition_probes import STUCK, DRIFT

    plan = dict(control="a", probe="b", relation="query", mode="query-retry",
                endpoint=READ, path=["q"] * 3, recorded=True)
    a = dict(key=READ, via="mock", step=0, status=200, query="A", finishedAtStep=0)
    b = dict(a, step=1, query="B", finishedAtStep=1)
    points = [dict(input=v, rows=[v], busy=False, image="shot.png") for v in "ABB"]
    control = dict(id="transition:a", trace=dict(requests=[a, b], checkpoints=points, unused=[], blocked=[]))
    probe = deepcopy(control)
    probe["id"] = "transition:b"
    trace = probe["trace"]
    cp = trace["checkpoints"]
    trace["requests"][1]["status"] = 500
    cp[1].update(retryWindow=dict(attempts=1, quietMs=2200), rows=["A"], busy=True)
    cp[2].update(guard=dict(kind="disabled", confirmedMs=610), rows=["A"], busy=True)
    graph = dict(route="/page", edges=[], supplemental=[dict(id="q", source="query", action=dict(click="#q"))])
    dest = tmp_path / "render/page"
    dest.mkdir(parents=True)
    (dest / "shot.png").write_bytes(b"png")
    summarize(tmp_path, graph, [plan], 1, dict(candidates=[control, probe], stable=True))
    result = load_json(tmp_path / "results.json")
    assert result["evidence"] == dict(selected=1, completed=0, reviewable=1)
    assert result["blockedFindings"] == 1 and result["reviewGroups"][0]["reason"] == STUCK
    rows = {r["id"]: r for r in (control, probe)}
    cp[1]["busy"] = False
    assert assess(plan, rows, True)[0] == "guarded"
    cp[2] = points[2]
    trace["requests"].extend([dict(b, status=500, query="other"), dict(b, step=2, finishedAtStep=2)])
    assert assess(plan, rows, True)[0] == "inconclusive"
    cp[1]["retryWindow"]["attempts"] = 2
    assert assess(plan, rows, True) == ("candidate", DRIFT)
    trace["requests"][2]["query"] = "B"
    assert assess(plan, rows, True)[0] == "observed"


def test_interruption_only_flags_the_same_dialog_after_verified_delivery():
    from scripts.transition_probes import REOPENED

    plan = dict(control="a", probe="b", relation="interrupt", mode="cancel-late",
                endpoint=KEY, path=["open", "submit", "cancel"])
    event = dict(step=1, key=KEY, via="mock", status="pending")
    points = [dict(dialog=visible) for visible in (True, True, False, False)]
    control = dict(trace=dict(requests=[event], checkpoints=points, unused=[], blocked=[]))
    probe = deepcopy(control)
    sent = probe["trace"]["requests"][0]
    sent.update(status=500, deliveredAtStep=3, finishedAtStep=3)
    last = probe["trace"]["checkpoints"][3]
    rows = {"transition:a": control, "transition:b": probe}
    assert assess(plan, rows, True)[0] == "observed"
    last.update(dialog=True, sameCancel=False)
    assert assess(plan, rows, True)[0] == "observed"
    last["sameCancel"] = True
    assert assess(plan, rows, True) == ("candidate", REOPENED)
    points[3]["dialog"] = True
    assert assess(plan, rows, True)[0] == "inconclusive"
    points[3]["dialog"] = False
    sent["deliveredAtStep"] = 2
    assert assess(plan, rows, True)[0] == "inconclusive"
