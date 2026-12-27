import json

from scripts.compare_states import compare, functional


def test_compare_batches_excludes_baseline_and_checks_for_churn(tmp_path):
    for run in ("old", "new"):
        for batch in ("fields", "clicks"):
            folder = tmp_path / run / "5-render" / batch
            folder.mkdir(parents=True)
            page = dict(route="/p", stable=True, baselineUnits=["u1"],
                        candidates=[dict(id="c", units=[run])],
                        states=[dict(id="c01", hash="repeat"), dict(id="baseline", hash="base")])
            (folder / "report.json").write_text(json.dumps([page]))
    report = compare(tmp_path / "old", tmp_path / "new")
    assert report["before"]["states"] == report["after"]["states"] == 2
    assert report["before"]["distinctDOM"] == 1
    assert report["missingUnits"] == [("/p", "old")] and not report["missingCases"]


def test_functional_compare_retains_different_verdicts(tmp_path):
    out = tmp_path / "functional"
    (out / "render").mkdir(parents=True)
    states = [{"id": "baseline", "from": ["baseline"]}, {"id": "c01", "from": ["function:a", "function:b"]}]
    (out / "render/report.json").write_text(json.dumps([dict(route="/p", states=states)]))
    rows = [dict(route="/p", id=k, status=s, trace={"checkpoints": [{"hash": k}, {"hash": "end"}]})
            for k, s in [("a", "pass"), ("b", "candidate")]]
    (out / "results.json").write_text(json.dumps(dict(results=rows)))
    metrics = functional(tmp_path)
    assert (metrics["finalStates"], metrics["stepDOM"], metrics["intermediateOnlyDOM"]) == (1, 3, 2)
    assert len(metrics["mixedVerdicts"]) == 1
