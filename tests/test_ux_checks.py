"""Planner-independent verdicts and evidence boundaries for single-page UX checks."""
from copy import deepcopy
import subprocess

import pytest

from scripts import function_replay, ux_checks
from scripts.function_pipeline import summarize


def sample(status=500, **ui):
    signal = dict(settled=True, quietMs=2000, inline=False, edited=0, cleared=0, closed=0,
                  disabled=False, loading=False)
    signal.update(ui)
    point = dict(function="edit", outcome="failure", messages=[], ux=signal, checks=[dict(ok=True)])
    event = dict(step=0, finishedAtStep=0, status=status, via="mock", key="PUT /items/1")
    return dict(id="case", route="/items", status="pass", failed=[],
                trace=dict(checkpoints=[point], requests=[event]))


def check(row, op="update"):
    return ux_checks.apply([row], {"functions": [dict(id="edit", op=op)]})


def test_draft_and_loading_are_independent_and_replayable():
    row = sample(edited=2, cleared=1, disabled=True, loading=True, beforeWait=dict(disabled=True, loading=True))
    checks = check(row)
    assert set(checks["hits"]) == {"silent-failure", "draft-lost", "busy", "disabled"}
    assert checks["promoted"] == ["case"]
    assert row["status"] == "candidate" and len(row["failed"]) == 4
    assert len(function_replay.group_candidates([row], {}, "demo")) == 1


@pytest.mark.parametrize("state", ["pending", "held", "missing", "different-step", "inconclusive"])
def test_no_failure_inferred_from_incomplete_request_or_scenario(state):
    row = sample(edited=1, cleared=1)
    ev = row["trace"]["requests"][0]
    if state == "missing":
        del ev["finishedAtStep"]
    elif state == "different-step":
        ev["finishedAtStep"] = 1
    elif state == "inconclusive":
        row["status"] = state
    else:
        ev["status"] = state
    assert not check(row)["hits"]


def test_short_observation_or_inline_warning_does_not_imply_silent_failure():
    assert not check(sample(quietMs=450, loading=True))["hits"]
    assert not check(sample(inline=True))["hits"]
    assert not check(sample(edited=1, cleared=1, inline=True), op="query")["hits"]
    row = sample()
    row["trace"]["checkpoints"][0]["checks"] = [
        dict(ok=True, check=dict(staleWithoutFeedback=".row"), actual=dict(feedback=True))]
    assert not check(row, op="query")["hits"]


def test_duplicate_writes_compare_query_and_body_without_logging_them(skill_root):
    subprocess.run(["node", "-e", """
      const { replay } = require('./tools/function-runtime');
      const assert = require('node:assert/strict');
      const endpoint = 'PUT /items';
      const rt = replay({steps: [{respond:[{endpoint}]}, {respond:[{endpoint}]}]}, []);
      (async () => {
        const page = { evaluate: async () => {} };
        await rt.begin(page, 0);
        for (const id of [1, 2, 2]) rt.answer(endpoint, {name:'sample-secret'}, {id});
        await rt.begin(page, 1);
        rt.answer(endpoint, {name:'sample-secret'}, {id:2});
        assert.deepEqual(rt.trace().requests.map(r => r.sameBody), [undefined, false, true, undefined]);
        assert(!JSON.stringify(rt.trace()).includes('sample-secret'));
      })();
    """], cwd=skill_root, check=True)


def test_distinct_toasts_only_and_ignore_negated_success():
    row = sample()
    messages = row["trace"]["checkpoints"][0]["messages"]
    messages.extend([dict(element=1, text="保存未成功")] * 2)
    assert not check(deepcopy(row))["hits"]
    messages[:] = [dict(element=i, text="保存成功") for i in (1, 2)]
    assert set(check(row)["hits"]) == {"false-success", "duplicate-notice"}


def test_multiple_fields_and_explicitly_expected_requests():
    row = sample(200, refresh=[dict(oldVisible=True, newVisible=False), dict(oldVisible=False, newVisible=True)])
    events = row["trace"]["requests"]
    events.extend([dict(events[0], sameBody=True), dict(step=0, finishedAtStep=0, key="GET /items", via="fixture")])
    assert set(check(deepcopy(row))["hits"]) == {"duplicate-write", "stale-list"}
    row["trace"]["checkpoints"][0]["checks"] = [dict(check=dict(request="PUT /items/1", count=2), ok=True)]
    assert set(check(row)["hits"]) == {"stale-list"}


def test_original_issue_identity_and_failed_controls(tmp_path):
    graph = dict(functions=[dict(id="edit", op="update")], edges=[])
    cases = [dict(id=n, why="test", scenario=dict(steps=[{}])) for n in ("control", "variant", "unrelated")]
    reports = [dict(id="function:" + c["id"], trace=sample()["trace"]) for c in cases]
    point = reports[0]["trace"]["checkpoints"][0]
    point["checks"] = [dict(ok=False, check=dict(request="PUT /items/1"))]
    result = summarize(graph, {"/items": cases}, [dict(route="/items", candidates=reports)],
                       [], tmp_path, {"variant": "control"})
    assert result["counts"] == {"inconclusive": 2, "candidate": 1}
    assert result["uxChecks"]["promoted"] == ["unrelated"]
    assert (tmp_path / "ux-checks.json").exists()

    original = sample()
    original["failed"] = original["trace"]["checkpoints"][0]["checks"] = point["checks"]
    original["status"] = "candidate"
    before = function_replay.fingerprint("project", original, None)
    assert check(original)["hits"] == {"silent-failure": 1}
    assert before == function_replay.fingerprint("project", original, None)


def test_replay_keeps_primary_failure_separate_from_transient_signal(tmp_path):
    row = sample()
    row.update(status="candidate", issueId="primary")
    result = dict(results=[row], uxChecks=check(row))
    assert result["uxChecks"]["hits"] == {"silent-failure": 1}

    def repeat(folder, subset):
        repeated = deepcopy(row)
        point = repeated["trace"]["checkpoints"][0]
        point["uxChecks"] = {"silent-failure": False} if folder.name == "1" else {}
        return dict(results=[repeated])

    index = function_replay.reproduce(tmp_path, result, {"/items": [{"id": "case"}]}, {}, 2, repeat)
    assert index["stableGroups"] == 1
    assert index["scenarios"][0]["uxSignals"] == [
        dict(step=1, code="silent-failure", attempts=[False, None], stable=False)]
