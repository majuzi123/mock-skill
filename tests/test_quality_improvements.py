"""Regression coverage for effective coverage, depth evidence and quality metrics."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from argparse import Namespace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from scripts._lib import load_json, write_json
from scripts.proposal_audit import audit, audit_many, prepare_supplement, supplement_allowed_targets
from scripts.quality_metrics import collect as collect_quality
from scripts.state_sequences import assess, compile_cases, experiments, graph_from_run, summarize
from scripts.review_queue import validate as validate_review
from scripts.graph_planner import validate as validate_plan
from scripts.transition_probes import assess_model, assess_special, specialized_case


ROOT = Path(__file__).resolve().parents[1]
KEY = "POST /api/save"
BG = "GET /api/options"


def node(source: str, *args: str, cwd: Path = ROOT):
    proc = subprocess.run(["node", "-e", source, *args], cwd=cwd, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    return json.loads(proc.stdout)


def png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (2, 2), (244, 244, 244)).save(path, format="PNG")


def test_multi_request_transition_replays_background_seed_without_blocking():
    result = node(r"""
      const {replay} = require('./tools/function-runtime');
      const rt = replay({transition:true, steps:[{respond:[
        {endpoint:'POST /api/save', required:true, pending:true},
        {endpoint:'GET /api/options', background:true, recorded:true}
      ]}]}, new Map([
        ['GET /api/options', {status:200, json:{items:[1]}}],
        ['POST /api/save', {status:200, json:{ok:true}}]
      ]));
      const page = {evaluate:async()=>{}};
      (async()=>{
        await rt.begin(page, 0);
        rt.answer('POST /api/save', {});
        const bg = rt.answer('GET /api/options');
        const trace = rt.trace();
        console.log(JSON.stringify({bg, requests:trace.requests, blocked:trace.blocked,
          background:trace.backgroundRequests, unused:trace.unused}));
      })();
    """)
    assert result["bg"]["seed"] is True
    assert result["blocked"] == [] and result["unused"] == []
    assert result["requests"][1]["via"] == "seed" and result["requests"][1]["background"] is True
    assert result["background"][0]["reason"] == "recorded normal response"


def test_transition_runtime_does_not_disguise_unplanned_target_as_background():
    result = node(r"""
      const {replay} = require('./tools/function-runtime');
      const rt = replay({transition:true, steps:[
        {respond:[{endpoint:'POST /api/save', required:true, pending:true}]},
        {respond:[]}
      ]}, new Map());
      const page = {evaluate:async()=>{}};
      (async()=>{
        rt.answer('POST /api/save', {});
        await rt.begin(page, 0);
        rt.answer('POST /api/save', {});
        await rt.begin(page, 1);
        rt.answer('POST /api/save', {});
        rt.answer('GET /api/options', {});
        const trace = rt.trace();
        console.log(JSON.stringify({requests:trace.requests,
          background:trace.backgroundRequests || []}));
      })();
    """)
    assert result["requests"][0]["step"] == -1
    assert result["requests"][0]["via"] == "background-pending"
    assert result["requests"][0]["background"] is True
    assert result["requests"][2]["via"] == "unexpected-target"
    assert result["requests"][2]["step"] == 1
    assert not result["requests"][2].get("background")
    assert result["requests"][3]["via"] == "background-pending"
    assert result["requests"][3]["background"] is True
    assert [row["key"] for row in result["background"]] == [KEY, BG]


def test_compiled_transition_keeps_other_requests_as_explicit_background(tmp_path):
    folder = tmp_path / "run"
    cfg = folder / "config.explore.json"
    write_json(cfg, dict(base="http://localhost", pages=["/page"]))
    url = "http://localhost/page"
    write_json(folder / "3-checklist/clicks.json", {"/page": [dict(id="save", actions=[dict(click="#save")])]})
    write_json(folder / "5-render/clicks/report.json", [dict(
        route="/page", url=url, finalUrl=url, stable=True,
        states=[dict(id="saved", finalUrl=url)],
        candidates=[dict(id="click:save", outcome="new:saved", units=[], actionErrors=[],
                         controlId="click:save",
                         actionRequests=[dict(key=KEY, step=1, recorded=False, occurrences=1),
                                         dict(key=BG, step=1, recorded=True, occurrences=1)],
                         followup=dict(key=KEY, step=1, recorded=False, applied=True))],
    )])
    graph = graph_from_run(folder)
    plan = next(p for p in experiments(graph) if p["endpoint"] == KEY and p["relation"] == "repeat")
    assert plan["path"] == ["e1", "e1"]
    cases = compile_cases(graph, [plan])
    probe = next(c for c in cases if c["id"] == plan["probe"])
    assert len(probe["scenario"]["steps"]) == 2
    replies = probe["scenario"]["steps"][0]["respond"]
    assert replies[0]["endpoint"] == KEY and replies[0]["pending"] is True
    background = next(r for r in replies if r["endpoint"] == BG)
    assert background["background"] is True and background["recorded"] is True


def test_compiled_transition_keeps_recorded_repeat_target_out_of_background(tmp_path):
    folder = tmp_path / "run"
    cfg = folder / "config.explore.json"
    write_json(cfg, dict(base="http://localhost", pages=["/page"]))
    url = "http://localhost/page"
    write_json(folder / "3-checklist/clicks.json", {"/page": [dict(id="query", actions=[dict(click="#query")])]})
    write_json(folder / "5-render/clicks/report.json", [dict(
        route="/page", url=url, finalUrl=url, stable=True,
        states=[dict(id="queried", finalUrl=url)],
        candidates=[dict(id="click:query", outcome="new:queried", units=[], actionErrors=[],
                         controlId="click:query",
                         actionRequests=[dict(key="GET /api/list", step=1, recorded=True, occurrences=1)],
                         followup=dict(key="GET /api/list", step=1, recorded=True, applied=True))],
    )])
    graph = graph_from_run(folder)
    plan = next(p for p in experiments(graph) if p["endpoint"] == "GET /api/list" and p["relation"] == "repeat")
    cases = compile_cases(graph, [plan])
    probe = next(c for c in cases if c["id"] == plan["probe"])
    second = probe["scenario"]["steps"][1]["respond"]
    target = next(r for r in second if r["endpoint"] == "GET /api/list")
    assert target["recorded"] is True and not target.get("background")


def test_stable_guard_is_operation_restricted_and_missing_control_is_distinct():
    plan = dict(control="a", probe="b", path=["e1", "e1"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=True)
    first = dict(via="mock", step=0, key=KEY, status="pending")
    control = dict(trace=dict(requests=[first], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = dict(trace=dict(requests=[first], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe["trace"]["checkpoints"][1].update(image="mask.png", guard=dict(
        kind="loading-mask", code="loading-mask", category="operation-restricted", confirmedMs=700))
    assert assess(plan, {"transition:a": control, "transition:b": probe}, True) == ("guarded", "loading-mask")
    probe["trace"]["checkpoints"][1]["guard"] = dict(
        kind="hidden", code="selector-hidden", category="action-failure", confirmedMs=700)
    assert assess(plan, {"transition:a": control, "transition:b": probe}, True) == (
        "inconclusive", "probe: unverified guard")
    isolated = dict(trace=dict(requests=[first], checkpoints=[{}, {}], unused=[],
                               blocked=[dict(key=KEY, step=1,
                                             message="target request not observed at step 2")]))
    status, reason = assess(plan, {"transition:a": control, "transition:b": isolated}, True)
    assert status == "inconclusive"
    assert "request isolation failed" in reason and KEY in reason and "step 2" in reason

    states = node(r"""
      const {targetState} = require('./tools/function-runtime');
      const missing = {locator:()=>({count:async()=>0})};
      const disabled = {locator:()=>({count:async()=>1, evaluate:async()=> 'disabled'})};
      const hiddenFallback = {locator:(sel)=>{
        if (sel.includes('#fallback') && sel.includes('visible=true')) return {count:async()=>1, evaluate:async()=>null};
        if (sel === '#fallback') return {count:async()=>1};
        if (sel === '#hidden' || sel.includes('#hidden >> visible=true')) return {count:async()=>sel === '#hidden' ? 1 : 0};
        return {count:async()=>0};
      }};
      const {replay} = require('./tools/function-runtime');
      const rt = replay({transition:true, steps:[]}, new Map());
      const page = {locator:()=>({count:async()=>1}), url:()=> 'http://test/other'};
      (async()=>console.log(JSON.stringify([
        await targetState(missing, {click:'#gone', follow:false}, true),
        await targetState(missing, {click:'#gone', follow:true}, true),
        await targetState(disabled, {click:'#save', follow:true}, true),
        await targetState(hiddenFallback, {click:'#hidden', or:'#fallback', follow:true}, true),
        await rt.classifyActionFailure(page, {click:'#save'}, Error('left page'), 'http://test/start'),
      ])))();
    """)
    assert states[0]["kind"] == "selector-missing"
    assert states[1]["kind"] == "disappeared"
    assert states[2]["kind"] == "disabled"
    assert states[3] is None
    assert states[4]["code"] == "page-navigated"

    categories = node(r"""
      const {replay} = require('./tools/function-runtime');
      const rt = replay({transition:true, steps:[]}, new Map());
      const page = {locator:()=>({count:async()=>0}), url:()=> 'http://test/start'};
      (async()=>console.log(JSON.stringify([
        await rt.classifyActionFailure(page, {click:'#missing'}, Error('missing'), null),
        await rt.classifyActionFailure(page, {click:'#gone', follow:true}, Error('gone'), null),
      ])))();
    """)
    assert categories[0]["code"] == "selector-missing" and categories[0]["category"] == "action-failure"
    assert categories[1]["code"] == "button-disappeared" and categories[1]["category"] == "operation-restricted"

    repeated = node(r"""
      const {targetState} = require('./tools/function-runtime');
      const first = {evaluate:async()=>null};
      const shown = {count:async()=>2, first:()=>first};
      const page = {locator:()=>shown};
      (async()=>console.log(JSON.stringify([
        await targetState(page, {click:'[data-uxb~="row"]', repeatedBlock:true}, true),
        await targetState(page, {click:'[data-uxb~="row"]'}, true),
      ])))();
    """)
    assert repeated[0] is None
    assert repeated[1]["kind"] == "ambiguous-selector"


def test_non_unique_target_trigger_records_concrete_request_and_step():
    plan = dict(control="a", probe="b", path=["e1", "e1"], mode="pending",
                relation="repeat", recorded=False, endpoint=KEY, formSubmit=True, targetOccurrences=1)
    event = dict(via="mock", step=0, key=KEY, status="pending")
    control = dict(trace=dict(requests=[event], checkpoints=[{}, {}], blocked=[], unused=[]))
    probe = dict(trace=dict(requests=[event, dict(event)], checkpoints=[{}, {}], blocked=[], unused=[]))
    status, reason = assess(plan, {"transition:a": control, "transition:b": probe}, True)
    assert status == "inconclusive"
    assert "trigger count mismatch" in reason and KEY in reason and "step 1" in reason


def test_model_depth_accepts_repeated_target_and_safe_background_requests():
    plan = dict(path=["e1", "e2"], trigger=1, endpoint=KEY, mode="late",
                expect="observe", cancellations=[], targetOccurrences=2)

    def trace(probe):
        target = dict(key=KEY, step=0, via="mock", status="pending")
        background = dict(key=BG, step=0, via="background-pending", status="pending", background=True)
        if probe:
            target.update(status=200, deliveredAtStep=2, finishedAtStep=2)
            background = dict(key=BG, step=0, via="seed", status=200, background=True, finishedAtStep=0)
        return dict(requests=[target, dict(target), background],
                    checkpoints=[{}, {}, {}, {}], blocked=[], unused=[])

    status, reason = assess_model(plan, {"control": trace(False), "probe": trace(True)},
                                  {"control": trace(False)["checkpoints"],
                                   "probe": trace(True)["checkpoints"]})
    assert (status, reason) == ("observed", "model sequence replayed, compare evidence")

    bad = trace(True)
    bad["requests"].append(dict(key="GET /api/not-recorded", step=0, via="mock", status=200))
    points = {"control": trace(False)["checkpoints"], "probe": bad["checkpoints"]}
    status, reason = assess_model(plan, {"control": trace(False), "probe": bad}, points)
    assert status == "inconclusive" and "unverified request sequence" in reason


def test_model_plan_attributes_same_endpoint_repeated_by_a_later_click():
    graph = dict(route="/page", dialogs=[], backgroundReads=[BG], edges=[
        dict(id="e1", start="root", to="step", requests={KEY: False}, submits=[],
             action={"click": "#first"}, source="click:first", requestLog=[
                 dict(key=KEY, recorded=False, occurrences=1),
                 dict(key=BG, recorded=True, occurrences=1)]),
        dict(id="e2", start="step", to="root", requests={KEY: True}, submits=[],
             action={"click": "#second"}, source="click:second", requestLog=[
                 dict(key=KEY, recorded=True, occurrences=1)]),
    ])
    accepted, rejected = validate_plan(graph, [], [dict(
        path=["e1", "e2"], trigger=1, endpoint=KEY, mode="late-error", expect="observe",
        hypothesis="the later click repeats the target request")], 5)
    assert rejected == [] and accepted[0]["targetCounts"] == [
        dict(step=1, expected=1), dict(step=2, expected=1)]
    plan = accepted[0]
    edges = {edge["id"]: edge for edge in graph["edges"]}
    case = specialized_case(plan, edges, "probe")
    first, second = case["scenario"]["steps"][:2]
    assert next(r for r in first["respond"] if r["endpoint"] == BG)["background"] is True
    repeated = next(r for r in second["respond"] if r["endpoint"] == KEY)
    assert repeated["recorded"] is True and repeated["required"] is True and not repeated.get("background")

    def trace(probe):
        target = dict(key=KEY, step=0, via="mock", status="pending")
        if probe:
            target.update(status=500, deliveredAtStep=2, finishedAtStep=2)
        return dict(requests=[
            target,
            dict(key=KEY, step=1, via="mock", status=200, finishedAtStep=1),
            dict(key=BG, step=0, via="seed", status=200, background=True, finishedAtStep=0),
        ], checkpoints=[{}, {}, {}, {}], blocked=[], unused=[])

    control, probe = trace(False), trace(True)
    assert assess_model(plan, {"control": control, "probe": probe}, {
        "control": control["checkpoints"], "probe": probe["checkpoints"]}) == (
            "observed", "model sequence replayed, compare evidence")
    probe["requests"].append(dict(key=KEY, step=2, via="mock", status=200))
    assert assess_model(plan, {"control": control, "probe": probe}, {
        "control": control["checkpoints"], "probe": probe["checkpoints"]}) == (
            "inconclusive", f"probe: target request count mismatch for {KEY} at step 3 "
                            "(expected 0, observed 1)")


def test_model_depth_classifies_confirmed_operation_guard():
    plan = dict(path=["e1", "e2"], trigger=1, endpoint=KEY, mode="late",
                expect="observe", cancellations=[], targetOccurrences=1)
    control = dict(checkpoints=[{}, {}, {}, {}], requests=[
        dict(key=KEY, step=0, via="mock", status="pending")])
    probe = dict(checkpoints=[{}, dict(image="step.png", guard=dict(
        kind="loading-mask", code="loading-mask", confirmedMs=750)), {}, {}], requests=[
        dict(key=KEY, step=0, via="mock", status=200, deliveredAtStep=2, finishedAtStep=2)])
    points = {"control": control["checkpoints"], "probe": probe["checkpoints"]}
    assert assess_model(plan, {"control": control, "probe": probe}, points) == ("guarded", "loading-mask")


def test_dialog_depth_keeps_same_click_background_requests_from_invalidating_the_pair():
    plan = dict(relation="dialog", endpoint="u1", items=[], mode="reopen", path=["e1", "e2", "e3"])
    checkpoints = [dict(dialog=True, residue=False), dict(dialog=False, draftVerified=True, residue=False),
                   dict(dialog=True, residue=False)]
    trace = dict(requests=[dict(key=BG, step=0, background=True, status=200, via="seed")],
                 checkpoints=checkpoints)
    assert assess_special(plan, {"control": trace, "probe": trace}) == ("observed", "reopened without draft marker")


def test_unresolvable_proposal_selector_fails_without_clicking_another_button(tmp_path):
    route = "/buttons.html"
    markup = """<!doctype html><script>window.clicked=0</script>
    <button class="edit" onclick="clicked++">Edit</button>
    <button class="edit" onclick="clicked++">Edit</button>
    <button data-uxb="row-edit" onclick="document.querySelector('#row-result').textContent='first';clicked++">Row</button>
    <button data-uxb="row-edit" onclick="clicked++">Row</button>
    <button id="disabled-save" disabled onclick="clicked++">Save</button>
    <button id="safe-fallback" onclick="document.querySelector('#row-result').textContent='fallback';clicked++">Safe</button>
    <p id="row-result">none</p>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(markup.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        cfg = tmp_path / "config.json"
        write_json(cfg, dict(base=base, settle=200))
        cand = tmp_path / "candidates.json"
        write_json(cand, {route: [
            dict(id="ambiguous", source="llm", target="u1", why="same-name rows", actions=[dict(click=".edit")]),
            dict(id="disabled", source="llm", target="u2", why="disabled action", actions=[dict(click="#disabled-save")]),
            dict(id="disabled-fallback", source="llm", target="u4", why="disabled primary must not use fallback",
                 actions=[dict(click="#disabled-save", **{"or": "#safe-fallback"})]),
            dict(id="missing-fallback", source="llm", target="u5", why="missing primary may use unique fallback",
                 actions=[dict(click="#missing-primary", **{"or": "#safe-fallback"})]),
            dict(id="block", source="click", kind="click", why="source-scoped row block",
                 actions=[dict(click="[data-uxb~='row-edit']")]),
        ]})
        out = tmp_path / "out"
        subprocess.run(["node", "tools/explore.js", "--config", cfg, "--pages", route,
                        "--out", out, "--fast", "--no-freeze", "--no-checklist",
                        "--candidates", cand], cwd=ROOT, check=True, capture_output=True)
        page = load_json(out / "report.json")[0]
        rows = {c["id"]: c for c in page["candidates"]}
        row = rows["llm:ambiguous"]
        assert row["actionErrors"] and "matched 2 visible" in row["actionErrors"][0]
        assert row["actionFailures"][0]["code"] == "ambiguous-selector"
        assert row["outcome"] == "same-as-baseline" and row["trace"] is None
        disabled = rows["llm:disabled"]
        assert disabled["actionFailures"][0]["code"] == "stable-disabled"
        assert disabled["outcome"] == "same-as-baseline"
        disabled_fallback = rows["llm:disabled-fallback"]
        assert disabled_fallback["actionFailures"][0]["code"] == "stable-disabled"
        assert disabled_fallback["outcome"] == "same-as-baseline"
        assert disabled_fallback["trace"] is None
        missing_fallback = rows["llm:missing-fallback"]
        assert missing_fallback["actionFailures"] == []
        assert missing_fallback["outcome"].startswith("new:")
        block = rows["click:block"]
        assert block["actionFailures"] == [] and block["outcome"].startswith("new:")
    finally:
        server.shutdown()


def test_container_scoped_proposal_clicks_only_its_unique_row(tmp_path):
    route = "/rows.html"
    markup = """<!doctype html><script>window.clicked=[]</script>
    <div class="row"><button class="edit" onclick="clicked.push(1);out.textContent='row1'">Edit</button></div>
    <div class="row"><button class="edit" onclick="clicked.push(2);out.textContent='row2'">Edit</button></div>
    <p id="out">none</p>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(markup.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        cfg = tmp_path / "config.json"
        write_json(cfg, dict(base=base, settle=200))
        cand = tmp_path / "candidates.json"
        write_json(cand, {route: [dict(id="row1", source="llm", target="u1", why="first row",
                                       actions=[dict(click=".edit", within=".row:nth-of-type(1)")])]})
        out = tmp_path / "out"
        subprocess.run(["node", "tools/explore.js", "--config", cfg, "--pages", route,
                        "--out", out, "--fast", "--no-freeze", "--no-checklist",
                        "--candidates", cand], cwd=ROOT, check=True, capture_output=True)
        page = load_json(out / "report.json")[0]
        row = next(c for c in page["candidates"] if c["id"] == "llm:row1")
        assert not row["actionErrors"] and row["actionFailures"] == []
        state = next(s for s in page["states"] if s["id"] != "baseline")
        assert "row1" in state["text"] and "row2" not in state["text"]
    finally:
        server.shutdown()


def test_proposal_targets_are_never_dropped_and_content_hits_are_unique(tmp_path):
    targets = tmp_path / "targets.json"
    write_json(targets, {"/page": dict(targets=[dict(target="u1"), dict(target="u2")])})
    candidates = tmp_path / "candidates.json"
    write_json(candidates, {"/page": [
        dict(id="a", source="llm", target="u1 u2", units=[]),
        dict(id="b", source="llm", target="u1", units=[]),
    ]})
    skipped = tmp_path / "skipped.json"
    write_json(skipped, {"/page": []})
    report = tmp_path / "report.json"
    write_json(report, [dict(route="/page", invalid=[], states=[
        dict(id="baseline", **{"from": ["baseline"]}),
        dict(id="s1", **{"from": ["llm:a"]}),
    ], candidates=[
        dict(id="llm:a", source="llm", mergedIds=["a", "b"], target="u1 u2", outcome="new:s1", units=["u1"],
             targetVisible=["u1"], targetReached=True, actionErrors=[]),
        dict(id="llm:b", source="llm", target="u1", outcome="merged:s1", units=["u1"],
             targetVisible=["u1"], targetReached=False, actionErrors=[]),
    ])])
    result = audit(targets, candidates, skipped, report)
    rows = {row["target"]: row for row in result["targets"]}
    assert rows["u1"]["status"] == "content-hit"
    assert rows["u2"]["status"] == "executed-not-hit"
    assert result["metrics"]["propose_content_hits"] == 1
    assert result["metrics"]["propose_target_hits"] == 1
    assert result["metrics"]["propose_new_states"] == 1
    assert rows["u2"]["candidateIds"] == ["a"]

    write_json(report, [dict(route="/page", invalid=[], states=[dict(id="baseline")], candidates=[])])
    missing = audit(targets, candidates, skipped, report)
    assert missing["metrics"]["propose_skipped_by_reason"]["not-executed"] == 2
    write_json(candidates, {"/page": [dict(id="a", source="llm", target="u1", units=[])]})
    missing = audit(targets, candidates, skipped, report)
    assert {r["target"]: r["status"] for r in missing["targets"]} == {"u1": "not-executed", "u2": "no-proposal"}
    assert missing["metrics"]["propose_skipped_by_reason"]["not-executed"] == 1
    assert missing["metrics"]["propose_skipped_by_reason"]["no-proposal"] == 1


def test_proposal_ledger_distinguishes_rejected_and_operationally_restricted(tmp_path):
    targets = tmp_path / "targets.json"
    write_json(targets, {"/page": dict(targets=[dict(target=t) for t in ("u1", "u2", "u3")])})
    candidates = tmp_path / "candidates.json"
    write_json(candidates, {"/page": [
        dict(id="bad", source="llm", target="u1"),
        dict(id="blocked", source="llm", target="u2", actions=[dict(click="#save")]),
        dict(id="clean", source="llm", target="u3"),
    ]})
    skipped = tmp_path / "skipped.json"
    write_json(skipped, {"/page": []})
    report = tmp_path / "report.json"
    write_json(report, [dict(route="/page", invalid=[dict(id="llm:bad", why="endpoint missing")], candidates=[
        dict(id="llm:blocked", source="llm", target="u2", units=[], actionErrors=["[stable-disabled] save is disabled"],
             actionFailures=[dict(code="stable-disabled", detail="save is disabled")]),
        dict(id="llm:clean", source="llm", target="u3", units=[], actionErrors=[]),
    ], states=[])])
    result = audit(targets, candidates, skipped, report)
    rows = {row["target"]: row for row in result["targets"]}
    assert rows["u1"]["status"] == "proposal-rejected"
    assert rows["u2"]["status"] == "operation-restricted"
    assert rows["u3"]["status"] == "executed-not-hit"


def test_proposal_action_failures_keep_restriction_invalid_and_action_failed_separate(tmp_path):
    failures = {
        "u1": dict(code="stable-disabled", category="operation-restricted", detail="save stayed disabled"),
        "u2": dict(code="loading-mask", category="operation-restricted", detail="loading mask covered save"),
        "u3": dict(code="button-disappeared", category="operation-restricted", detail="save disappeared"),
        "u4": dict(code="ambiguous-selector", category="action-failure", detail="matched two visible saves"),
        "u5": dict(code="click-timeout", category="action-failure", detail="click timed out"),
        "u6": dict(code="page-navigated", category="action-failure", detail="left the expected page"),
        "u7": dict(code="action-failed", category="action-failure", detail="unexpected click error"),
    }
    targets = tmp_path / "targets.json"
    write_json(targets, {"/page": dict(targets=[dict(target=target) for target in failures])})
    candidates = tmp_path / "candidates.json"
    write_json(candidates, {"/page": [
        dict(id=f"cand-{target}", source="llm", target=target)
        for target in failures
    ]})
    skipped = tmp_path / "skipped.json"
    write_json(skipped, {"/page": []})
    report = tmp_path / "report.json"
    write_json(report, [dict(route="/page", invalid=[], states=[], candidates=[
        dict(id=f"llm:cand-{target}", source="llm", target=target, units=[],
             actionErrors=[f"[{failure['code']}] {failure['detail']}"],
             actionFailures=[failure])
        for target, failure in failures.items()
    ])])

    result = audit(targets, candidates, skipped, report)
    rows = {row["target"]: row for row in result["targets"]}
    expected = {
        "u1": "operation-restricted", "u2": "operation-restricted", "u3": "operation-restricted",
        "u4": "proposal-invalid", "u5": "action-failed", "u6": "action-failed", "u7": "action-failed",
    }
    assert {target: row["status"] for target, row in rows.items()} == expected
    assert result["metrics"]["propose_action_failure_kinds"] == {
        "action-failed": 3, "operation-restricted": 3, "proposal-invalid": 1,
    }
    for target, failure in failures.items():
        status = rows[target]["candidateStatuses"][0]
        assert status["code"] == failure["code"]
        assert status["category"] == failure["category"]
        assert status["detail"] == failure["detail"]
        assert failure["detail"] in status["reason"]


def test_supplement_round_is_bounded_deduplicated_and_merged_into_ledger(tmp_path):
    primary = {"/page": [dict(id="base", source="llm", target="u1", actions=[dict(click="#save")])]}
    extra = {"/page": [
        dict(id="dup", source="llm", target="u1", actions=[dict(click="#save")]),
        dict(id="alternative", source="llm", target="u1", actions=[dict(click="#more")]),
        dict(id="outside", source="llm", target="u9", actions=[dict(click="#other")]),
    ]}
    filtered, meta = prepare_supplement(primary, extra, {"/page": {"u1"}}, max_candidates=2)
    assert [row["id"] for row in filtered["/page"]] == ["supp-alternative"]
    reasons = {row.get("id"): row["reason"] for row in meta["rejected"]}
    assert reasons["dup"] == "duplicate-execution" and reasons["outside"] == "outside-supplement-targets"

    targets = tmp_path / "targets.json"
    write_json(targets, {"/page": dict(targets=[dict(target="u1")])})
    primary_path = tmp_path / "primary.json"
    extra_path = tmp_path / "extra.json"
    skipped = tmp_path / "skipped.json"
    write_json(primary_path, primary)
    write_json(extra_path, filtered)
    write_json(skipped, {"/page": []})
    first = tmp_path / "first-report.json"
    second = tmp_path / "supp-report.json"
    write_json(first, [dict(route="/page", invalid=[], states=[], candidates=[
        dict(id="llm:base", source="llm", target="u1", units=[], actionErrors=[], outcome="same-as-baseline")])])
    write_json(second, [dict(route="/page", invalid=[], states=[dict(id="s1", **{"from": ["llm:supp-alternative"]})], candidates=[
        dict(id="llm:supp-alternative", source="llm", target="u1", units=["u1"], actionErrors=[], outcome="new:s1")])])
    ledger = audit_many(targets, [primary_path, extra_path], [skipped], [first, second])
    assert ledger["targets"][0]["status"] == "content-hit"
    assert ledger["metrics"]["propose_candidates"] == 2
    assert ledger["metrics"]["propose_executed"] == 2


def test_supplement_selection_prioritizes_fixable_failures_over_model_skips():
    remaining = {"/page": ["u82", "u119", "u107", "u631"]}
    ledger = [
        dict(route="/page", target="u82", status="model-skipped", reason="static prop"),
        dict(route="/page", target="u119", status="proposal-invalid", reason="selector-missing: no button"),
        dict(route="/page", target="u107", status="executed-not-hit"),
        dict(route="/page", target="u631", status="proposal-invalid", reason="ambiguous-selector: matched 2 visible elements"),
    ]
    selected = supplement_allowed_targets(remaining, ledger, 3)
    assert selected == {"/page": {"u631", "u107", "u119"}}


def test_supplement_selection_gives_action_failures_their_own_priority():
    remaining = {"/page": ["u631", "u500", "u119", "u600", "u82"]}
    ledger = [
        dict(route="/page", target="u631", status="proposal-invalid", reason="ambiguous-selector: matched 2 visible elements"),
        dict(route="/page", target="u500", status="action-failed", reason="click-timeout: click timed out"),
        dict(route="/page", target="u119", status="proposal-invalid", reason="selector-missing: no button"),
        dict(route="/page", target="u600", status="operation-restricted", reason="stable-disabled: save disabled"),
        dict(route="/page", target="u82", status="model-skipped", reason="static prop"),
    ]
    assert supplement_allowed_targets(remaining, ledger, 3) == {
        "/page": {"u631", "u500", "u119"},
    }


def proposal_pipeline(tmp_path, *, budget: int, skip_llm: bool):
    from main import Pipeline

    (tmp_path / "src").mkdir()
    (tmp_path / "src/Page.vue").write_text("<template><div /></template>", encoding="utf-8")
    config = tmp_path / "project.json"
    write_json(config, dict(root=".", base="http://127.0.0.1:9", pages={"/page": "src/Page.vue"}))
    args = Namespace(command="run", config=config, out=tmp_path / "out", node_modules=None,
                     force=False, propose_supplement_budget=budget, skip_llm=skip_llm)
    pipe = Pipeline(args)
    write_json(pipe.targets, {"/page": dict(targets=[dict(target="u1")])})
    write_json(pipe.cand_llm, {"/page": []})
    write_json(pipe.skipped, {"/page": []})
    return pipe


def test_empty_first_round_still_creates_and_renders_targeted_supplement(tmp_path):
    pipe = proposal_pipeline(tmp_path, budget=1, skip_llm=False)
    llm_calls = []
    renders = []

    def fake_llm(step, prompt, done, what):
        assert (pipe.out / "4-propose/proposal-ledger.json").is_file()
        llm_calls.append((step, prompt.read_text(encoding="utf-8")))
        write_json(pipe.cand_supp, {"/page": [
            dict(id="alternative", source="llm", target="u1", actions=[dict(click="#show")]),
        ]})
        assert done()

    def fake_explore(step, name, candidates):
        renders.append((name, load_json(candidates)))
        assert name == "llm-supplement"
        write_json(pipe.runs / name / "report.json", [dict(
            route="/page", url="http://127.0.0.1:9/page", finalUrl="http://127.0.0.1:9/page",
            stable=True,
            states=[dict(id="shown", finalUrl="http://127.0.0.1:9/page", **{"from": ["llm:supp-alternative"]})],
            candidates=[dict(id="llm:supp-alternative", source="llm", target="u1", outcome="new:shown",
                             units=["u1"], targetVisible=["u1"], targetReached=True, actionErrors=[])],
        )])
        return pipe.runs / name

    pipe.llm = fake_llm
    pipe.explore = fake_explore
    result = pipe.step_render_proposals()

    assert result.startswith("1 proposals run, 1 reached their target")
    assert llm_calls and llm_calls[0][0] == "propose-supplement"
    assert '"target": "u1"' in llm_calls[0][1]
    assert pipe.prompt_supp.is_file()
    assert renders == [("llm-supplement", {"/page": [dict(
        id="supp-alternative", source="llm", target="u1", actions=[dict(click="#show")])]})]
    decision = load_json(pipe.out / "4-propose/supplement-decision.json")
    assert decision["budget"] == 1 and decision["targets"] == {"/page": ["u1"]}
    ledger = load_json(pipe.out / "4-propose/proposal-ledger.json")
    assert ledger["targets"][0]["status"] == "content-hit"
    assert ledger["metrics"]["propose_content_hits"] == 1


@pytest.mark.parametrize("budget,skip_llm", [(2, True), (0, False)])
def test_empty_first_round_returns_no_proposals_when_supplement_is_disabled(tmp_path, budget, skip_llm):
    pipe = proposal_pipeline(tmp_path, budget=budget, skip_llm=skip_llm)

    def unexpected(*args, **kwargs):
        raise AssertionError("supplement flow must stay disabled")

    pipe.llm = unexpected
    pipe.explore = unexpected
    assert pipe.step_render_proposals() == "no proposals to render"
    assert not pipe.prompt_supp.exists()
    ledger = load_json(pipe.out / "4-propose/proposal-ledger.json")
    assert ledger["metrics"]["propose_targets"] == 1
    assert ledger["targets"][0]["status"] == "no-proposal"


def test_display_contents_and_component_child_are_traceable_content_hits(tmp_path):
    route = "/content.html"
    markup = """<!doctype html>
    <div data-u="u1" style="display:contents"><span>Visible child</span></div>
    <div data-u="u4" style="display:contents"><span style="display:none">Hidden child</span></div>
    <div data-u="w4"><span data-u="w6">Only the first repeated component</span></div>
    <button id="open" onclick="document.querySelector('#slot').innerHTML='<div data-u=&quot;w2&quot;>Dialog body</div>'">Open</button>
    <button id="other" onclick="document.querySelector('#other-state').textContent='other changed'">Other</button>
    <div id="other-state"></div>
    <div id="slot"></div>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(markup.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        cfg = tmp_path / "config.json"
        write_json(cfg, dict(base=base, settle=150))
        inventory = tmp_path / "inventory.json"
        write_json(inventory, dict(units=[
            dict(id="u1", tag="div", file="src/Page.vue", kind="branch", observable="marker"),
            dict(id="u4", tag="div", file="src/Page.vue", kind="branch", observable="marker"),
            dict(id="w2", tag="div", file="src/components/DemoDialog.vue", kind="overlay", observable="marker"),
            dict(id="w3", tag="DemoDialog", file="src/Page.vue", kind="overlay", observable="marker"),
            dict(id="w4", tag="RepeatedDialog", file="src/Page.vue", kind="overlay", observable="marker"),
            dict(id="w5", tag="RepeatedDialog", file="src/Page.vue", kind="overlay", observable="marker"),
            dict(id="w6", tag="span", file="src/components/RepeatedDialog.vue", kind="branch", observable="marker"),
        ]))
        candidates = tmp_path / "candidates.json"
        write_json(candidates, {route: [
            dict(id="open-dialog", source="llm", target="w3", actions=[dict(click="#open")]),
            dict(id="ambiguous-component", source="llm", target="w5", actions=[dict(click="#other")]),
        ]})
        out = tmp_path / "out"
        subprocess.run(["node", "tools/explore.js", "--config", cfg, "--pages", route,
                        "--out", out, "--fast", "--no-freeze", "--no-checklist",
                        "--inventory", inventory, "--candidates", candidates],
                       cwd=ROOT, check=True, capture_output=True)
        page = load_json(out / "report.json")[0]
        assert "u1" in page["baselineUnits"]
        assert "u4" not in page["baselineUnits"]
        row = next(c for c in page["candidates"] if c["id"] == "llm:open-dialog")
        assert row["targetReached"] is True
        assert row["targetVisible"] == ["w3"]
        assert row["targetEvidence"]["w3"]["via"] == "component-child"
        assert row["targetEvidence"]["w3"]["witness"] == "w2"
        ambiguous = next(c for c in page["candidates"] if c["id"] == "llm:ambiguous-component")
        assert ambiguous["targetReached"] is False
        assert ambiguous["targetVisible"] == []
        assert "targetEvidence" not in ambiguous
    finally:
        server.shutdown()


def test_quality_metrics_deduplicate_breadth_and_depth_root_causes(tmp_path):
    out = tmp_path / "out"
    review = tmp_path / "review"
    run = review / "preview/run"
    packet_dir = run / "transition-packets"
    write_json(packet_dir / "TR-0001.json", dict(
        transitionId="TR-0001", transition=dict(pageId="page", action="save failed"),
        cause=dict(endpoint=KEY, actions=["click #save"]), imagesToInspect=[]))
    write_json(packet_dir / "DR-0001.json", dict(
        transitionId="DR-0001", transition=dict(pageId="page", action="save duplicate"),
        depthEvidence=dict(rootCause=dict(page="/page", endpoint=KEY, operations=["click #save"], phenomenon="save failed")),
        imagesToInspect=[]))
    write_json(run / "ai-findings.json", {"findings": [
        dict(id="AI-1", transitionId="TR-0001", issueKey="breadth-save", title="save fails without feedback"),
        dict(id="AI-2", transitionId="DR-0001", issueKey="depth-save", title="save fails without feedback"),
    ]})
    write_json(run / "transition-review-ledger.json", {"entries": [
        dict(transitionId="TR-0001", status="finding"), dict(transitionId="DR-0001", status="finding")]})
    write_json(run / "review-batches/TR-0001.json", dict(kind="review-batch", ids=["TR-0001", "DR-0001"], compare=True))
    (review / "select.txt").parent.mkdir(parents=True, exist_ok=True)
    (review / "select.txt").write_text("fields/page/missing\n", encoding="utf-8")
    started = int(time.time()) - 120
    finished = started + 20
    state = dict(run=dict(startedAt=started), usage=dict(modelCalls=2),
                 done=dict(render=dict(seconds=5), propose=dict(seconds=3),
                           review=dict(seconds=8, at=datetime.fromtimestamp(finished).strftime("%Y-%m-%d %H:%M:%S")),
                           summary=dict(seconds=1, at=datetime.fromtimestamp(started + 100).strftime("%Y-%m-%d %H:%M:%S"))))
    metrics = collect_quality(out, state, review, out / "proposal-ledger.json", None)
    assert metrics["review_findings_raw"] == 2
    assert metrics["review_root_cause_count"] == 1
    assert metrics["review_batch_count"] == 1 and metrics["review_batches_with_compare"] == 1
    assert metrics["missing_screenshots"] == 1
    assert metrics["wall_seconds"] == 20 and metrics["auto_seconds"] == 8 and metrics["review_seconds"] == 8


def test_depth_review_validator_requires_traceable_control_path_endpoint_and_images():
    packet = dict(
        schemaVersion=1, transitionId="DR-0001", transition=dict(pageId="page"),
        reviewRules=["UX-01"], imagesToInspect=["pages/a.png", "pages/b.png"],
        depthEvidence=dict(controlId="s1", probeId="s2", endpoint=KEY,
                           operationPath=[dict(step=1, action=dict(click="#save"))]),
    )
    finding = dict(
        ruleId="UX-01", severity="major", confidence="proven", issueKey="duplicate-save",
        title="save can be clicked twice", evidence=["pages/b.png"],
        depthTrace=dict(controlId="s1", probeId="s2", endpoint=KEY,
                        operationPath=[dict(step=1, action=dict(click="#save"))],
                        screenshots=["pages/b.png"]),
    )
    result = dict(transitionId="DR-0001", verdict="finding", imagesInspected=packet["imagesToInspect"],
                  ruleResults=[dict(ruleId="UX-01", status="finding", observation="duplicate request observed")],
                  findings=[finding])
    assert validate_review(packet, result, require_issue_key=True) == []
    broken = dict(result, findings=[{k: v for k, v in finding.items() if k != "depthTrace"}])
    assert any("depthTrace" in error for error in validate_review(packet, broken, require_issue_key=True))


def test_depth_results_become_review_packets_readable_by_existing_queue(tmp_path):
    breadth = tmp_path / "breadth/page"
    write_json(breadth / "report.json", dict(route="/page", states=[dict(id="baseline", **{"from": []})], candidates=[]))
    png(breadth / "baseline.png")

    depth = tmp_path / "transitions"
    write_json(depth / "graph.json", dict(route="/page", edges=[dict(
        id="e1", source="click:save", action=dict(click="#save"), to="saved")], supplemental=[]))
    write_json(depth / "results.json", dict(
        planned=1, replays=2, edges=1, supplemental=0, reviewGroups=[], pairs=[dict(
            control="s1", probe="s2", path=["e1"], relation="repeat", mode="pending",
            endpoint=KEY, status="candidate", reason="same form request repeated while pending")],
        metrics={}))
    render = depth / "render"
    png(render / "page/s1-step-1.png")
    png(render / "page/s2-step-1.png")
    write_json(render / "report.json", [dict(route="/page", candidates=[
        dict(id="transition:s1", actionErrors=[], trace=dict(
            requests=[dict(key=KEY, step=0, status="pending", via="mock")],
            checkpoints=[dict(image="s1-step-1.png", outcome="click", treeHash="a", hash="a", units=[],
                              messages=[], checks=[])])),
        dict(id="transition:s2", actionErrors=[], trace=dict(
            requests=[dict(key=KEY, step=0, status="pending", via="mock"),
                      dict(key=KEY, step=1, status="pending", via="mock", repeatedPending=True)],
            checkpoints=[dict(image="s2-step-1.png", outcome="click", treeHash="a", hash="a", units=[],
                              messages=[], checks=[])])),
    ])])
    review = tmp_path / "review"
    subprocess.run(["node", "tools/states-to-review.js", "--runs", str(breadth.parent),
                    "--out", str(review), "--depth", str(depth)], cwd=ROOT, check=True,
                   capture_output=True)
    packet = load_json(review / "preview/run/transition-packets/DR-0001.json")
    assert packet["depthEvidence"]["controlId"] == "s1"
    assert packet["depthEvidence"]["probeId"] == "s2"
    assert packet["depthEvidence"]["endpoint"] == KEY
    assert packet["depthEvidence"]["probe"]["requests"][1]["repeatedPending"] is True
    assert all((review / "preview" / image).is_file() for image in packet["imagesToInspect"])
    listed = subprocess.run([sys.executable, "scripts/review_queue.py", "list", "--root", str(review)],
                            cwd=ROOT, check=True, capture_output=True, text=True)
    assert "DR-0001" in listed.stdout
