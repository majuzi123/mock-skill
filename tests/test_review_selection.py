from scripts.review_selection import prioritize


def test_risk_selection_keeps_full_mode_and_fills_duplicates():
    keys = ["endpoints/a/1", "fields/b/1", "clicks/c/1", "endpoints/d/2", "fields/e/1"]
    states = {k: {"from": [k]} for k in keys}
    states[keys[-1]].update(toasts=["failure"] * 6)
    states[keys[-2]].update({"from": ["pending GET /me", "empty GET /me data.permissions"]})
    assert prioritize(keys, states, 0) == keys
    assert prioritize(keys, states, 2) == keys[-1:-3:-1]
    for state in states.values():
        state["hash"] = "same"
    assert len(set(prioritize(keys, states, 4))) == 4


def test_ordinary_states_and_duplicate_causes():
    keys = ["fields/a/1", "fields/a/2", "clicks/c/1"]
    states = {k: {} for k in keys}
    assert prioritize(keys, states, 2) == keys[:2]
    for k in keys[:2]:
        states[k]["from"] = ["empty GET /menus data"]
    assert prioritize(keys, states, 2) == [keys[0], keys[2]]


def test_submit_and_failed_write_replace_stress_cases_without_more_slots():
    keys = [f"fields/a/{i}" for i in range(12)] + ["clicks2/b/normal", "clicks2/b/error"]
    states = {k: {"from": ["shape:many " + k], "hash": k} for k in keys}
    click = 'click:click "New Role" > "Confirm" src/form.vue:7'
    states[keys[-2]]["from"] = [click]
    states[keys[-1]]["from"] = [click + " then http500 POST /role"]
    chosen = prioritize(keys, states, 12)
    assert len(set(chosen)) == 12 and set(keys[-2:]) <= set(chosen)
    assert prioritize(keys, states, 0) == keys
    assert prioritize(keys, states, 12) == chosen


def test_only_actual_click_paths_are_prioritized():
    from scripts.review_selection import action_risk
    click = 'click:click "添加" > "确 定" form.vue:1'
    failure = click + " then http500 POST /edit"
    assert action_risk({"from": [failure]})[0] == "submit-failure"
    assert action_risk({"from": [click, failure]})[0] == "submit"
    assert not action_risk({"from": [failure], "actionErrors": ["timeout"]})[0]
    assert not action_risk({"from": [failure], "skippedActions": ["save"]})[0]
    assert action_risk({"from": [click + " then pending POST /item"]})[0] == "action-pending"
    assert not action_risk({"from": [failure.replace("确 定", "取消")]})[0]
    assert not action_risk({"from": ['click:click "搜索" then http500 POST /list']})[0]
    assert action_risk({"from": [click + " then http500 GET /list"]})[0] == "action-failure"


def test_identical_screen_uses_failed_submit_instead_of_just_open():
    keys = [f"fields/a/{i}" for i in range(5)] + ["clicks/a/open", "clicks2/a/failure"]
    states = {k: {"from": [k]} for k in keys}
    states[keys[-2]] = {"hash": "dialog", "from": ['click:click "添加"']}
    states[keys[-1]] = {"hash": "dialog", "from": ['click:click "添加" > "保存" then timeout PUT /item']}
    chosen = prioritize(keys, states, 6)
    assert keys[-1] in chosen and keys[-2] not in chosen


def test_action_reservation_keeps_only_screen_on_each_page():
    keys = [f"fields/{page}/x" for page in "abcdef"] + ["clicks2/c/save"]
    states = {k: {"from": [k]} for k in keys}
    states[keys[-1]] = {"from": ['click:click "编辑" > "保存权限"']}
    chosen = prioritize(keys, states, 6)
    assert keys[-1] in chosen
    assert {k.split("/")[1] for k in chosen} == set("abcdef")


def test_cli_defaults_to_full_review_and_accepts_explicit_sample(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.page_budget.guarded", lambda: True)
    import json
    import sys
    import main

    (tmp_path / "src").mkdir()
    (tmp_path / "src/Page.vue").touch()
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"root": ".", "base": "http://localhost", "pages": {"/page": "src/Page.vue"}}))
    out = tmp_path / "out"
    folder = out / "5-render/fields/page"
    folder.mkdir(parents=True)
    states = [{"id": "baseline"}] + [{"id": str(i)} for i in range(15)]
    (folder / "report.json").write_text(json.dumps({"states": states}))
    selected = []

    def capture(pipe):
        selected.append(pipe.choose_states(["fields"], pipe.args.review_limit))
        return 0

    monkeypatch.setattr(main.Pipeline, "run", capture)
    for options in ([], ["--review-limit", "0"], ["--review-limit", "12"]):
        monkeypatch.setattr(sys, "argv", ["main.py", "run", "--config", str(cfg), "--out", str(out), *options])
        assert main.main() == 0
    assert selected[0] == selected[1] == [f"fields/page/{i}" for i in range(15)]
    assert len(selected[2]) == 12
