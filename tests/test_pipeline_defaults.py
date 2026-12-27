"""CLI defaults, coverage caps and per-stage resume behaviour."""
import json
import subprocess
import sys

import pytest

import main
from scripts import function_pipeline, page_budget


@pytest.fixture
def config(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/Page.vue").touch()
    path = tmp_path / "project.json"
    path.write_text(json.dumps({"root": ".", "base": "http://127.0.0.1:9",
                                "pages": {"/page": "src/Page.vue"}}))
    return path


@pytest.fixture
def cli(config, monkeypatch, tmp_path):
    monkeypatch.setattr(page_budget, "guarded", lambda: True)
    monkeypatch.setattr(main.Pipeline, "run", lambda self: self)
    monkeypatch.setattr(function_pipeline, "run", lambda pipe: pipe)
    def call(*flags, command="run"):
        monkeypatch.setattr(sys, "argv", ["main.py", command, "--config", str(config),
                                          "--out", str(tmp_path / "out"), *flags])
        return main.main()
    return call


def test_default_profile_and_opt_out(cli):
    args = cli().args
    assert args.risk_driven and args.depth_all and args.page_seconds == 600
    assert args.compact_review and args.review_batch_size == 6
    assert all(getattr(args, flag) for flag in main.RISK_DEFAULTS)
    assert args.max_clicks == args.max_probe_clicks == args.max_fields == args.review_limit == 0
    assert args.depth_limit == 0 and args.click_depth == 4
    limited = cli("--depth-limit", "3", "--no-share-timeouts", "--no-action-followups").args
    assert limited.depth_limit == 3 and not limited.depth_all
    assert not limited.share_timeouts and not limited.action_followups and limited.reuse_assets
    off = cli("--no-risk-driven", "--no-depth", "--no-compact-review").args
    assert not off.depth_all and off.page_seconds is None and off.review_batch_size == 4
    assert not any(getattr(off, flag) for flag in main.RISK_DEFAULTS)
    assert not cli("--legacy").args.risk_driven
    assert not cli("--no-risk-order").args.risk_stop
    assert not cli("--no-light-explore").args.stop_repeated_errors
    assert not cli("--no-request-activity").args.light_explore


@pytest.mark.parametrize("flag,value", [
    ("--max-fields", "-1"), ("--max-clicks", "-1"), ("--max-probe-clicks", "-1"),
    ("--click-depth", "0"), ("--review-jobs", "0"), ("--max-fields", "many"),
])
def test_invalid_budget_fails_at_parse_time(cli, flag, value):
    with pytest.raises(SystemExit) as exc:
        cli(flag, value)
    assert exc.value.code == 2


def test_risk_first_only_for_rules(cli):
    rules = cli(command="functions").args
    assert rules.limit == 0 and rules.risk_first and rules.probe_guard_release
    for strategy in ("llm", "hybrid"):
        args = cli("--strategy", strategy, command="functions").args
        assert not args.risk_first and not args.probe_guard_release
    old = cli("--no-risk-first", "--limit", "30", command="functions").args
    assert not old.risk_first and old.limit == 30


@pytest.mark.parametrize("flag,value,first", [
    ("--max-fields", "80", "checklist"), ("--max-clicks", "50", "render-checklist"),
    ("--click-depth", "7", "render-checklist"), ("--max-probe-clicks", "4", "links"),
    ("--no-action-followups", None, "render-checklist"),
    ("--no-probe-guard-release", None, "depth"), ("--no-depth", None, "summary"),
])
def test_resume_invalidates_changed_options_once(cli, flag, value, first):
    calls = []
    def simulate(*flags):
        pipe = cli("--skip-llm", *flags)
        pipe.preflight = lambda: None
        for name in main.NAMES:
            setattr(pipe, "step_" + name.replace("-", "_"), lambda step=name: calls.append(step) or "ok")
        assert pipe.run_steps() == 0
        return pipe
    simulate()
    calls.clear()
    flags = [flag, value] if value else [flag]
    pipe = simulate(*flags)
    assert calls[0] == first and calls[-1] == "summary"
    if first == "depth":
        assert calls == ["depth", "summary"]
    if flag == "--no-depth":
        assert "depth" not in pipe.state["done"]
    calls.clear()
    simulate(*flags)
    assert not calls


def test_each_route_gets_its_own_watchdog(config, tmp_path, monkeypatch):
    cfg = json.loads(config.read_text())
    cfg["pages"] = dict.fromkeys(["/a/b", "/a-b"], "src/Page.vue")
    config.write_text(json.dumps(cfg))
    out = tmp_path / "out"
    calls = []
    def supervise(command, dest, seconds):
        assert command[-1] == f"--out={dest}"
        calls.append((command[-2], dest, seconds))
        return 124 if len(calls) == 1 else 0
    monkeypatch.setattr(page_budget, "supervise", supervise)
    monkeypatch.setattr(page_budget, "guarded", lambda: False)
    monkeypatch.setattr(sys, "argv", ["main.py", "run", "--config", str(config), "--out", str(out)])
    assert main.main() == 124
    assert [r for r, _, _ in calls] == ["--page=/a/b", "--page=/a-b"]
    assert len({d for _, d, _ in calls}) == 2
    assert all(seconds == 600 and dest.parent == out for _, dest, seconds in calls)
    assert json.loads((out / "page-results.json").read_text()) == {"/a/b": 124, "/a-b": 0}


def test_click_reports_are_not_capped_at_six(cli):
    pipe = cli("--click-depth", "10")
    for name in ("clicks10", "clicks2", "clicks", "clicks7", "clicks-other"):
        (pipe.runs / name).mkdir()
        (pipe.runs / name / "report.json").write_text("[]")
    assert pipe.click_names() == ["clicks", "clicks2", "clicks7", "clicks10"]


def test_zero_field_limit_does_not_fall_back_to_forty(tmp_path, skill_root):
    page = tmp_path / "page"
    page.mkdir()
    (page / "report.json").write_text('{"route":"/page"}')
    (page / "seeds.json").write_text(json.dumps({"GET /api": {"body": [{f"f{i}": i for i in range(30)}]}}))
    target = tmp_path / "fields.json"
    for limit, expected in [(0, 60), (7, 7)]:
        subprocess.run(["node", skill_root / "tools/data-shapes.js", "--run", tmp_path, "--out", target,
                        "--max", str(limit)], check=True)
        assert len(json.loads(target.read_text())["/page"]) == expected


def test_unlimited_clicks_include_entries_beyond_twenty_five(tmp_path, skill_root):
    def write(name, value):
        path = tmp_path / name
        path.write_text(json.dumps(value))
        return path

    pages = {"/page": "src/Page.vue"}
    buttons = [dict(id=f"b{i}", label=f"Open {i}", action={"click": f"#b{i}"},
                    file="src/Page.vue", line=i, predicted=[], edges=[]) for i in range(28)]
    page = dict(buttons=buttons, level=0, units=[], paths={}, reach={}, kinds={})
    prepared = write("prepared", dict(inputs=dict(root=str(tmp_path), pages=pages), pages={"/page": page}))
    out = tmp_path / "clicks.json"
    for limit, expected in [(0, 28), (5, 5)]:
        subprocess.run(["node", skill_root / "tools/block-graph.js", "--root", tmp_path,
                        "--pages", json.dumps(pages), "--prepared", prepared,
                        "--inventory", write("inventory", {"units": []}),
                        "--baseline", write("baseline", [{"route": "/page", "baselineUnits": []}]),
                        "--state", tmp_path / "graph", "--out", out, "--max", str(limit)], check=True)
        assert len(json.loads(out.read_text())["/page"]) == expected
