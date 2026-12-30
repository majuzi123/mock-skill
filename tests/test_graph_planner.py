import os
from copy import deepcopy

from scripts import graph_planner as planner
from scripts._lib import load_json, write_json
from scripts.state_sequences import assess, compile_cases, experiments

READ = "GET /rows"
WRITE = "POST /save"


def edge(n, start, to, requests=None, **fields):
    return dict(id=f"e{n}", start=start, to=to, source=f"click:click button{n} src/Page.vue:1",
                action=dict(click=f"#private-selector{n}"), requests=requests or {},
                units=fields.pop("units", []), submits=fields.pop("submits", []),
                prefix=fields.pop("prefix", []), **fields)


GRAPH = dict(route="/page", edges=[
    edge(1, "root", "edit", units=["panel"]),
    edge(2, "edit", "saved", {WRITE: False}, prefix=["e1"], submits=[WRITE]),
    edge(3, "root", "new", units=["panel"]),
    edge(4, "root", "results", {READ: True}),
    edge(5, "root", "unknown", {"GET /other": False})],
    supplemental=[dict(id="x1", source="Cancel", action=dict(click="#cancel"))],
    dialogs=[dict(unit="panel", open="e1", cancel="x1", reopen="e3")])
PLAN = dict(path=["e1", "e2", "x1", "e3"], trigger=2, endpoint=WRITE,
            mode="late", expect="draft", hypothesis="late change")
RULES = experiments(GRAPH)


def test_compact_input_and_untrusted_output():
    ctx = planner.context(GRAPH, RULES)
    assert len(ctx["edges"]) == 5 and "private-selector" not in str(ctx)
    assert len(ctx["covered"]) == len(RULES)
    bad = [None, dict(PLAN, trigger=True), dict(PLAN, endpoint=READ), dict(PLAN, background="GET /evil"),
           dict(PLAN, path=["e1","e2","e3"]), dict(PLAN, path=["e1","e2","x1","z"]),
           dict(PLAN, path=["e5","e1"], trigger=1, endpoint="GET /other"),
           dict(PLAN, path=["e1","e2","x1"], mode="late-error", expect="observe"),
           dict(PLAN, path=["e4","e4"], trigger=1, endpoint=READ, expect="observe"),
           dict(PLAN, click="script"), dict(PLAN, path=["e1"]*11)]
    accepted, skipped = planner.validate(GRAPH, RULES, bad + [PLAN, PLAN, dict(PLAN, mode="late-error")], 1)
    assert len(accepted) == 1 and accepted[0]["path"] == PLAN["path"]
    assert len(skipped) == len(bad)+2
    assert [p["reason"] for p in skipped[-2:]] == ["duplicate", "limit"]


def test_arbitrary_recorded_path_and_control_reuse():
    seq = dict(PLAN, path=["e4","e1","x1","e3"], trigger=1, endpoint=READ)
    accepted, rejected = planner.validate(GRAPH, RULES, [seq, dict(seq, mode="late-error")], 5)
    assert not rejected
    control, late, error = compile_cases(GRAPH, accepted)
    assert accepted[0]["control"] == accepted[1]["control"] == control["id"]
    assert late["scenario"]["steps"][0]["respond"][0]["recorded"]
    assert error["scenario"]["steps"][0]["respond"][0]["status"] == 500
    assert [a["click"] for a in late["actions"] if "click" in a] == [
        "#private-selector4","#private-selector1","#cancel","#private-selector3"]


def test_request_and_draft_evidence():
    accepted, _ = planner.validate(GRAPH, RULES, [PLAN], 5)
    compile_cases(GRAPH, accepted)
    base = dict(draftVerified=True, residue=True, dialog=True, draftInTable=False)
    trace = dict(checkpoints=[{}, dict(dialog=True), dict(dialog=False), dict(residue=False), base, base, base], blocked=[], unused=[],
                 requests=[dict(step=1, key=WRITE, via="mock", status="pending")])
    probe = deepcopy(trace)
    probe["requests"][0].update(status=200, deliveredAtStep=5, finishedAtStep=5, synthetic=True)
    probe["checkpoints"][-1] = dict(dialog=False, draftInTable=True)
    rows = {"transition:m1": dict(trace=trace), "transition:m2": dict(trace=probe)}
    assert assess(accepted[0], rows, True)[0] == "candidate"
    probe["requests"][0]["finishedAtStep"] = 3
    assert assess(accepted[0], rows, True)[0] == "inconclusive"
    probe["requests"][0]["finishedAtStep"] = 5
    trace["checkpoints"][-1] = dict(residue=False)
    assert assess(accepted[0], rows, True)[0] == "inconclusive"


def test_command_handoff_and_bad_response(tmp_path):
    def ask(name, cmd):
        return planner.propose(tmp_path / name, GRAPH, RULES, 5, cmd, None, os.environ, 5)
    write_json(tmp_path / "fixture.json", [PLAN])
    accepted, info = ask("ok", "cat > input.txt && cat ../fixture.json > answer.json")
    assert len(accepted) == 1 and info["status"] == "generated"
    assert (tmp_path / "ok/input.txt").read_text() == (tmp_path / "ok/prompt.md").read_text()
    assert load_json(tmp_path / "ok/context.json")["route"] == "/page"
    for name, command in [("bad", "echo invalid"), ("fail", "exit 2"), ("object", "echo '{}'")]:
        accepted, info = ask(name, command)
        assert not accepted and info["status"] == "error"
