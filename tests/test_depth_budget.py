"""Exercise the optional depth stage independently of a dev server."""
import json
import subprocess
from types import SimpleNamespace

from main import Pipeline
from scripts.depth_budget import select


def choose(limit, missing=()):
    kinds = [("a", "retry"), ("b", "retry"), ("c", "enables"),
             ("control", "ordered-read"), ("late", "late-read")]
    plans, candidates, bindings = [], [], {}
    for key, kind in kinds:
        f = "edit" if kind.endswith("-read") else key
        plans.append(dict(id=key, kind=kind, steps=[dict(function=f), dict(function="next")]))
        bindings[f] = dict(entries=["btn"], edges=[dict(button="btn", status="confirmed")] if f == "b" else [])
        if key not in missing:
            candidates.append(dict(id=key, scenario=dict(steps=[{}, {}])))
    bindings["next"] = {}
    return select(plans, bindings, {"/page": candidates}, limit)


def test_preserves_pairs_and_uses_breadth_and_category_diversity():
    selected, skipped, groups = choose(4)
    assert [c["id"] for c in selected["/page"]] == ["control", "late", "b", "c"]
    assert [c["scenario"]["budgetGroup"] for c in selected["/page"]] == ["control", "control", "b", "c"]
    assert skipped == [{"id": "a", "reason": "budget"}]
    assert groups[1]["confirmedEntries"] == ["b"]
    assert groups[-1]["selected"] is False


def test_odd_budget_and_unavailable_control_never_run_half_a_pair():
    selected, skipped, _ = choose(1)
    assert [x["id"] for x in selected["/page"]] == ["b"]
    assert len(skipped) == 4
    _, skipped, _ = choose(8, missing=["control"])
    assert skipped == [dict(id="late", reason="incomplete control pair")]


def test_deadline_keeps_started_pairs_but_no_new_groups(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require("node:assert/strict");
      const {groupBudget, deadlineReserve, groupOrder} = require("./tools/render-control");
      let t = 100;
      const admit = groupBudget(1, () => t);
      assert(admit("/a", "pair"));
      t += 1000;
      assert(admit("/a", "pair"));
      assert(!admit("/a", "other"));
      assert(!admit("/b", "pair"));
      assert(!admit("/b"));
      assert(groupBudget(undefined)("/b", "pair"));
      let r = 100;
      const reserved = groupBudget(1, () => r, 600);
      assert(reserved("/a", "started"));
      r = 500;
      assert(reserved("/a", "started"));
      assert(!reserved("/a", "late"));
      assert.equal(deadlineReserve(30, 600000, 150000), 0);
      assert.equal(deadlineReserve(500, 600000, 150000), 50000);
      assert.equal(deadlineReserve(600, 600000, 150000), 150000);
      let low = 0;
      const short = groupBudget(30, () => low, deadlineReserve(30, 600000, 150000));
      assert(short("/a", "pair"));
      low = 29999;
      assert(short("/a", "other"));
      low = 30000;
      assert(!short("/a", "late"));
      assert.deepEqual(groupOrder(["a1", "b1", "a2", "b2"], s => s[0]), [0, 2, 1, 3]);
    """], cwd=skill_root, check=True)


def test_freeze_has_a_host_side_timeout_even_with_a_paused_page_clock(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require("node:assert/strict");
      const {serialize} = require("./tools/freeze");
      (async () => {
        const page = {evaluate: () => new Promise(() => {})};
        const started = Date.now();
        await assert.rejects(serialize(page, {timeoutMs: 30}), /freeze serialize timed out/);
        assert(Date.now() - started < 1000);
      })().catch((error) => { console.error(error); process.exit(1); });
    """], cwd=skill_root, check=True)


def test_changing_budget_keeps_broad_review_and_updates_summary(tmp_path):
    pipe = Pipeline.__new__(Pipeline)
    pipe.args = SimpleNamespace(from_step=None, to_step=None, force=False, depth_limit=4, depth_seconds=45)
    pipe.state_path = tmp_path / "state.json"
    from main import NAMES
    pipe.state = {"done": {k: {"result": "previous"} for k in NAMES if k != "depth"}}
    pipe.preflight = lambda: None
    calls = []
    pipe.step_depth = lambda: calls.append("depth") or "ok"
    pipe.step_summary = lambda: calls.append("summary") or "ok"
    pipe.run_steps()
    pipe.run_steps()
    assert calls == ["depth", "summary"]
    pipe.args.depth_seconds = 90
    pipe.run_steps()
    assert calls == ["depth", "summary"] * 2
    pipe.args.depth_step_evidence=True
    pipe.run_steps()
    pipe.run_steps()
    assert calls == ["depth", "summary"] * 3
    assert json.loads(pipe.state_path.read_text())["done"]["review"]["result"] == "previous"


def test_no_executable_plans_writes_empty_results_without_browser(tmp_path):
    from scripts.function_pipeline import run
    snapshot = tmp_path / "before" / "functional"
    snapshot.mkdir(parents=True)
    pages = {"/": "page.vue"}
    for name, data in [("input", dict(root=str(tmp_path), pages=pages)),
                       ("functions", dict(functions=[], edges=[])), ("bindings", {})]:
        (snapshot / (name + ".json")).write_text(json.dumps(data))
    args = SimpleNamespace(limit=4, jobs=2, route=None, from_graph=snapshot.parent, stage="run",
                           strategy="rules", risk_first=True, model=None, plans=None)
    pipe = SimpleNamespace(out=tmp_path, pages=pages, root=tmp_path, args=args)
    assert run(pipe) == 0
    assert json.loads((tmp_path / "functional/results.json").read_text())["results"] == []


def test_shared_read_control_has_priority_over_extra_timings():
    kinds = ["load-pending", "load-failure", "load-ok", "double-submit", "single-submit"]
    plans = [dict(id=k, kind=k, steps=[dict(function="edit")] * 2) for k in kinds]

    def schedule(keys, limit):
        cases = [dict(id=k, scenario=dict(steps=[{}, {}])) for k in keys]
        chosen, skipped, _ = select(plans, {"edit": {}}, {"/": cases}, limit)
        return [(c["id"], c["scenario"]["budgetGroup"]) for c in chosen.get("/", [])], skipped

    pair = [("load-ok", "load-ok"), ("load-failure", "load-ok")]
    assert schedule(kinds, 2)[0] == pair
    assert schedule(kinds, 3)[0] == pair + [("load-pending", "load-ok")]
    assert schedule(kinds, 4)[0] == pair + [("single-submit", "single-submit"), ("double-submit", "single-submit")]
    assert len(schedule(kinds, 5)[0]) == 5
    selected, skipped = schedule(kinds[:2], 3)
    assert not selected and all(s["reason"] == "incomplete control pair" for s in skipped)


def test_all_depth_and_uncapped_review_do_not_reuse_old_sample(tmp_path):
    pipe = Pipeline.__new__(Pipeline)
    pipe.args = SimpleNamespace(from_step=None, to_step=None, force=False, depth_limit=0, depth_all=True,
                                depth_seconds=None, review_limit="0", skip_llm=False)
    pipe.state_path = tmp_path / "state.json"
    from main import NAMES
    pipe.state = {"done": {k: {"result": "sample"} for k in NAMES}}
    pipe.preflight = lambda: None
    calls = []
    for name in ("depth", "review", "summary"):
        setattr(pipe, "step_" + name, lambda n=name: calls.append(n) or "done")
    pipe.run_steps()
    pipe.run_steps()
    assert calls == ["depth", "review", "summary"]
    pipe.runs = tmp_path
    folder = tmp_path / "fields" / "page"
    folder.mkdir(parents=True)
    states = [{"id": "baseline"}] + [{"id": str(i), "hash": "duplicate"} for i in range(35)]
    (folder / "report.json").write_text(json.dumps({"states": states}))
    assert len(pipe.choose_states(["fields"], 0)) == 35
    assert len(pipe.choose_states(["fields"], 12)) == 12
