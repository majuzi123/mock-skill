import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.function_pipeline import compile_plan, plan_rules, run, step_graph, validate
from scripts.function_replay import group_candidates, reproduce


def test_rules_ground_only_missing_then_repair_and_keep_budget_clean(tmp_path):
    snapshot = tmp_path / "snapshot" / "functional"
    snapshot.mkdir(parents=True)
    pages = {"/a": "a.vue"}
    for f in pages.values():
        (tmp_path / f).write_text('<input v-model="data.name"/>')
    nodes = [dict(id=k, route="/a", op="query", evidence=[]) for k in "ab"]
    bindings = {k: dict(entry="e", buttons={"e": {"action": {"click": "#"+k}}}) for k in "ab"}
    plans = [dict(id=k, hypothesis="two steps", steps=[dict(function=f, outcome="open") for f in "ab"])
             for k in ("1", "2")]
    for key, value in dict(input=dict(root=str(tmp_path), pages=pages), plans=plans, bindings=bindings,
                           functions=dict(functions=nodes, edges=[])).items():
        (snapshot / (key+".json")).write_text(json.dumps(value))
    calls = []

    def agent(name, prompt, done, what):
        data = json.loads(prompt.with_suffix(".json").read_text())
        assert set(data["bindings"]) == {"a", "b"}
        assert {s["file"] for s in data["source"]["snippets"]} == {"a.vue"}
        key, = data["reasons"]
        calls.append((name, key))
        reply = {"1": [dict(actions=["entry"], checks=[dict(selector="#a", visible=True)]),
                       dict(actions=["entry"], checks=[dict(request="GET /items"), dict(selector="#b", visible=True)])]}
        if name == "functional-repair":
            assert data["previous"]["1"] == [] and "entire path" in data["reasons"][key]
        else:
            reply = {"1": []} if key == "1" else {}
        Path(what).write_text(json.dumps(reply))

    args = SimpleNamespace(limit=0, jobs=1, route=None, from_graph=snapshot.parent, stage="plan", model=None,
                           strategy="rules", plans=snapshot/"plans.json", ground_missing=True, risk_first=True,
                           ground_batch_size=1)
    run(SimpleNamespace(args=args, pages=pages, root=tmp_path, out=tmp_path, llm=agent))
    assert calls == [("functional-ground", "1"), ("functional-repair", "1"), ("functional-ground", "2")]
    out = tmp_path/"functional"
    assert [s["id"] for s in json.loads((out/"budget.json").read_text())["blocked"]] == ["2"]
    assert [s["id"] for s in json.loads((out/"skipped.json").read_text())] == ["2"]
    assert [s["expandedBy"] for s in json.loads((out/"grounding.json").read_text())] == ["llm", None]
    case, = json.loads((out/"candidates.json").read_text())["/a"]
    assert [s["function"] for s in case["scenario"]["steps"]] == ["a", "b"]


def test_reject_mixed_routes_before_grounding_or_compilation():
    nodes = {k: dict(id=k, route="/"+k, op="query", label=k) for k in "ab"}
    plan = dict(id="one", hypothesis="test", steps=[dict(function=k, outcome="open") for k in "ab"])
    graph = dict(functions=list(nodes.values()), edges=[dict(type="affects", **{"from":"a", "to":"b"})])
    assert plan_rules(graph) == []
    with pytest.raises(ValueError, match="single page"):
        validate([plan], graph)
    for override in (None, [dict(checks=[dict(selector="#x", visible=True)])]*2):
        with pytest.raises(ValueError, match="single page"):
            compile_plan(plan, nodes, {}, {}, override)
    nodes["b"]["route"] = "/a"
    plan["steps"][1]["route"] = "/b"
    with pytest.raises(ValueError, match="single page"):
        validate([plan], graph)


def test_step_graph_ignores_legacy_navigation():
    points = [dict(route="/"+k, function=k, hash="same", outcome="open", checks=[dict(ok=True)]) for k in "ab"]
    row = dict(id="p", route="/a", status="pass", trace=dict(checkpoints=points))
    assert step_graph([row]) == {"nodes": [], "edges": []}


def test_reproduction_isolated_by_project_and_failure_with_control(tmp_path):
    point = dict(function="edit", outcome="open", checks=[dict(check=dict(selector="input", value="A"), ok=False)])
    candidate = dict(id="case", failed=point["checks"], route="/orders", status="candidate", trace=dict(checkpoints=[point]))
    control = dict(candidate, id="ok", status="pass")
    controls = {"case": "ok"}
    original = group_candidates([control, candidate], controls, "project")
    renamed = dict(candidate, id="new")
    assert original.keys() == group_candidates([control, renamed], {"new": "ok"}, "project").keys()
    assert original.keys() != group_candidates([control, renamed], {"new": "ok"}, "other").keys()
    values = [candidate, dict(candidate, issueId="different"), dict(candidate, status="pass"),
              dict(candidate, status="inconclusive")]

    def execute(folder, selected):
        assert [c["id"] for c in selected["/orders"]] == ["ok", "case"]
        return dict(results=[control, values.pop(0)])

    result = dict(results=[control, candidate])
    index = reproduce(tmp_path, result, {"/orders": [control, candidate, dict(id="skip")]}, controls, 4, execute)
    assert index["stableGroups"] == 0
    assert index["scenarios"][0]["counts"] == {"matched": 1, "different": 1, "pass": 1, "inconclusive": 1}
    assert len(result["results"]) == 2


def test_mock_must_reproduce_the_requested_failure():
    from scripts.function_pipeline import validate_grounding
    request = "POST /items"
    step = dict(function="add", outcome="failure", respond=[dict(endpoint=request)],
                checks=[dict(request=request), dict(message="failed")])
    candidate = dict(actions=[dict(click="button")], scenario=dict(steps=[step]))
    nodes = {"add": dict(api=request)}
    with pytest.raises(ValueError, match="contradicts"):
        validate_grounding({}, candidate, nodes)
    step["respond"][0]["status"] = 500
    validate_grounding({}, candidate, nodes)
    assert step["respond"][0]["required"]


def test_old_snapshot_is_scoped_without_changing_original(tmp_path):
    snapshot = tmp_path / "snapshot" / "functional"
    snapshot.mkdir(parents=True)
    pages = {"/a": "a.vue", "/b": "b.vue"}
    nodes = [dict(id="add", route="/a", op="create"), dict(id="use", route="/b", op="create"),
             dict(id="list", route="/b", op="list-view")]
    edges = [{"from": "add", "to": dest, "type": "affects"} for dest in ("use", "list")]
    graph = dict(functions=nodes, edges=edges)
    for name, data in dict(input=dict(root=str(tmp_path), pages=pages), functions=graph,
                           bindings={n["id"]: {} for n in nodes}).items():
        (snapshot / (name+".json")).write_text(json.dumps(data))
    args = SimpleNamespace(limit=0, jobs=1, route=None, from_graph=snapshot.parent, stage="graph",
                           model=None, strategy="rules", plans=None)
    assert run(SimpleNamespace(args=args, pages=pages, root=tmp_path, out=tmp_path)) == 0
    out = tmp_path / "functional"
    assert json.loads((out / "functions.json").read_text()) == dict(functions=nodes[:2], edges=[])
    assert json.loads((out / "bindings.json").read_text()) == {"add": {}, "use": {}}
    assert json.loads((snapshot / "functions.json").read_text()) == graph


def test_two_runs_of_same_issue_count_once_and_retain_evidence(tmp_path):
    from scripts.function_replay import collect_runs
    roots = [tmp_path/"old", tmp_path/"new"]
    for root in roots:
        folder = root/"functional"
        folder.mkdir(parents=True)
        row = dict(id=root.name, route="/a", status="candidate", issueId="shared")
        (folder/"results.json").write_text(json.dumps(dict(results=[row])))
    (folder/"reproduction.json").write_text(json.dumps(dict(scenarios=[dict(id="new", issueId="shared", stable=True)])))
    result = collect_runs(roots)
    assert result["groups"] == result["reproduced"] == 1
    assert len(result["issues"]["shared"]["runs"]) == 2
