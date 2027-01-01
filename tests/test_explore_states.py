"""explore.js run against small pages served here: what a candidate may send, skip or miss."""
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

LONG = "Averyveryverylongvaluewithoutanyspace0123456789" * 4

PAGES = {
    "/edit.html": """<div role="dialog">
<input id="title"><div class="el-form-item is-required">
  <div class="el-select" onclick="setTimeout(() => choices.hidden = false, 150)">
    <input role="combobox" aria-controls="choices" readonly>
  </div></div>
<div class="el-form-item is-required"><div style="min-height:20px" id="editor" contenteditable="true"></div></div>
<button id="submit" onclick="if (document.querySelector('#title').value && editor.innerText && chosen) fetch('/api/submit', {method:'POST'})">Save</button>
</div>
<ul id="choices" hidden><li role="option" onclick="chosen=true; choices.hidden=true">Alpha</li></ul>
<script>let chosen=false; fetch('/api/items');</script>""",
    # a click that writes and then reads again
    "/save.html": """<button id="save">save</button><ul id="list"></ul><p id="msg"></p>
<script>
async function load() { const j = await (await fetch('/api/items')).json(); list.innerHTML = j.data.map((x) => '<li>' + x.name + '</li>').join(''); }
save.onclick = async () => { const r = await fetch('/api/submit', { method: 'POST' }); msg.textContent = r.ok ? 'saved' : 'save failed'; await load(); };
load();
</script>""",
    # only the first row is used; its field "b" is read by the script and never shown
    "/rows.html": """<p id="a"></p>
<script>
fetch('/api/rows').then((r) => r.json()).then((j) => {
  const row = j.data[0];
  a.textContent = row.a;
  setTimeout(() => { document.title = row.b.split('-')[1].length; }, 0);
});
</script>""",
    # a request with a time limit given through AbortSignal.timeout
    "/slow.html": """<p id="out">waiting</p>
<script>
fetch('/api/slow', { signal: AbortSignal.timeout(5000) }).then((r) => r.json()).then(() => { out.textContent = 'loaded'; })
  .catch((e) => { out.textContent = 'gave up: ' + e.name; });
fetch('/api/other').then((r) => r.json());
</script>""",
    # two requests, each with its own message when it fails
    "/two.html": """<p id="p1">one ok</p><p id="p2">two ok</p>
<script>
fetch('/api/items').then((r) => { if (!r.ok) p1.textContent = 'one is down'; });
fetch('/api/other').then((r) => { if (!r.ok) p2.textContent = 'two is down'; });
</script>""",
}
API = {
    "/api/items": {"code": 0, "data": [{"name": "one"}, {"name": "two"}]},
    "/api/rows": {"code": 0, "data": [{"a": "first", "b": "left-right"}, {"a": "second", "b": "up-down"}]},
    "/api/slow": {"code": 0, "data": 1},
    "/api/other": {"code": 0, "data": 2},
    "/api/submit": {"code": 0, "data": None},
}


@pytest.fixture()
def site():
    writes = []

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            path = self.path.split("?")[0]
            if self.command != "GET":
                writes.append(f"{self.command} {path}")
            body, kind = (PAGES[path], "text/html") if path in PAGES else (json.dumps(API[path]), "application/json") if path in API else (None, None)
            if callable(body):
                body = body()
            self.send_response(200 if body is not None else 404)
            self.send_header("Content-Type", f"{kind or 'text/plain'}; charset=utf-8")
            self.end_headers()
            self.wfile.write((body or "").encode())

        do_GET = do_POST = do_PUT = do_DELETE = answer

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", writes
    server.shutdown()


def explore(skill_root, tmp_path, base, route, candidates=None, *, step_evidence=False, adaptive_paths=None, profile=False, **config):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"base": base, "settle": 300, **config}))
    argv = ["node", "tools/explore.js", "--config", cfg, "--pages", route, "--jobs", "4", "--out", tmp_path / "out", "--fast", "--no-freeze"]
    if profile:
        argv += ["--profile-render"]
    if step_evidence:
        argv += ["--step-evidence"]
    if adaptive_paths:
        (tmp_path / "adaptive.json").write_text(json.dumps({route: adaptive_paths}))
        argv += ["--adaptive-paths", tmp_path / "adaptive.json"]
    if candidates is not None:
        (tmp_path / "cands.json").write_text(json.dumps({route: candidates}))
        argv += ["--candidates", tmp_path / "cands.json", "--no-checklist"]
    subprocess.run(argv, cwd=skill_root, check=True, capture_output=True)
    page = json.loads((tmp_path / "out/report.json").read_text())[0]
    return {c["id"]: c for c in page["candidates"]}, {s["id"]: s for s in page["states"]}


def test_a_request_that_writes_never_reaches_the_backend_while_states_are_built(skill_root, tmp_path, site):
    base, writes = site
    click = {"id": "save", "source": "click", "kind": "click", "actions": [{"click": "#save"}]}
    got, states = explore(skill_root, tmp_path, base, "/save.html", [click])
    assert writes == []  # the click path ran once on its own and once for every request it sends
    assert got["click:save"]["mockedWrites"] == ["POST /api/submit"]
    after = {i.split(" then ")[1] for i in got if " then " in i}
    assert after == {"http500 POST /api/submit", "http500 GET /api/items", "pending GET /api/items", "empty GET /api/items"}
    failed = got["click:save then http500 POST /api/submit"]
    assert "save failed" in states[failed["outcome"].split(":")[1]]["text"]


def test_edit_submit_completes_visible_required_fields_with_paused_clock(skill_root, tmp_path, site):
    base, writes = site
    endpoint = "POST /api/submit"
    step = {"function": "edit", "outcome": "open", "respond": [{"endpoint": endpoint, "status": 200}],
            "checks": [{"request": endpoint, "count": 0}]}
    case = {"source": "function", "id": "edit", "scenario": {"steps": [step]},
            "actions": [{"begin": 0}, {"editSubmit": {"anchor": "#title", "submit": {"click": "#submit"}}},
                        {"checkpoint": 0}]}
    results, _ = explore(skill_root, tmp_path, base, "/edit.html", [case])
    row = results["function:edit"]
    assert not writes and not row["actionErrors"]
    point = row["trace"]["checkpoints"][0]
    assert point["edit"]["filled"] == ["anchor", "select", "editor"]
    assert point["checks"][0]["actual"] == 1 and not point["checks"][0]["ok"]


def test_a_field_that_was_not_seen_among_the_others_is_still_tried_where_it_belongs(skill_root, tmp_path, site):
    base, _ = site
    key = "GET /api/rows"
    fields = [{"id": f"long {key} data.0.{f}", "source": "shape", "kind": "shape-long", "endpoint": key, "set": [{"path": f"data.0.{f}", "value": LONG}]} for f in "ab"]
    got, states = explore(skill_root, tmp_path, base, "/rows.html", fields)
    b = got[f"shape:long {key} data.0.b"]
    # spread over the rows, the value of "b" sat in the second row and nothing happened; in the first row the script breaks
    assert b["outcome"] != "screened"
    problems = states.get(b["outcome"].split(":")[-1], {}).get("problems", []) + b.get("problems", [])
    assert any(p["check"] == "script-error" for p in problems)


def test_the_time_limit_of_a_fetch_is_known_by_its_request(skill_root, tmp_path, site):
    base, _ = site
    got, states = explore(skill_root, tmp_path, base, "/slow.html")
    late = got["timeout GET /api/slow"]
    assert late["timedOutAfter"] == 5000
    assert "gave up: TimeoutError" in states[late["outcome"].split(":")[1]]["text"]
    assert got["pending GET /api/slow"]["outcome"] != late["outcome"]
    # a request without a limit: nothing follows the wait
    assert got["timeout GET /api/other"]["timedOutAfter"] is None


def test_a_page_with_several_requests_is_also_tried_with_all_of_them_failing_at_once(skill_root, tmp_path, site):
    base, _ = site
    got, states = explore(skill_root, tmp_path, base, "/two.html")
    text = states[got["all http500"]["outcome"].split(":")[1]]["text"]
    assert "one is down" in text and "two is down" in text
    # one request alone is already covered by its own state: nothing is added for such a page
    (tmp_path / "out/report.json").unlink()
    got, _ = explore(skill_root, tmp_path, base, "/rows.html")
    assert "all http500" not in got


def test_single_page_runtime_allows_filters_and_stops_route_changes(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    monkeypatch.setitem(PAGES, "/start.html", """
        <button id="filter" onclick="location.hash='/list?page=2'">filter</button>
        <button id="leave" onclick="location.hash='/other'">leave</button>
        <script>fetch('/api/items')</script>""")
    route = "/start.html#/list"
    step = dict(function="query", outcome="open", respond=[], checks=[dict(selector="#filter", visible=True)])

    def case(name, click, last):
        return dict(source="function", id=name, scenario=dict(steps=[step, last]),
                    actions=[dict(begin=0), dict(click=click), dict(checkpoint=0), dict(begin=1), dict(checkpoint=1)])

    results, _ = explore(skill_root, tmp_path, base, route, [
        case("legacy", "#filter", dict(step, route="/target.html")),
        case("redirect", "#leave", step), case("filter", "#filter", step)])
    report = json.loads((tmp_path / "out/report.json").read_text())[0]
    assert not writes and report["invalid"] == [{"id": "function:legacy", "why": "all steps must stay on a single page"}]
    assert not (tmp_path / "out/target_html").exists()
    assert results["function:redirect"]["actionErrors"] == ["functional scenario left its starting page"]
    assert len(results["function:filter"]["trace"]["checkpoints"]) == 2
    assert not results["function:filter"]["actionErrors"]


def test_failed_search_distinguishes_stale_rows_from_feedback(skill_root, tmp_path, site, monkeypatch):
    from scripts.function_pipeline import compile_plan, infer_fixtures, plan_rules, summarize

    base, writes = site
    route = "/search.html"
    monkeypatch.setitem(PAGES, route, """
        <div>错误日志</div><input id="keyword"><button id="go">Search</button><p id="note"></p><ul></ul>
        <script>
        let retries = 0;
        async function search() {
          const value = retries && retries < 4 && window.dropField ? '' : document.querySelector('#keyword').value;
          const r = await fetch('/api/items?name=' + encodeURIComponent(value));
          const data = await r.json();
          const ul = document.querySelector('ul');
          if (!r.ok) {
            if (data.mode === 'changed') window.dropField = true;
            if (['auto','changed'].includes(data.mode) && retries++ < 3) {
              setTimeout(search, 1000);
              return;
            }
            if (data.mode === 'disabled') {
              document.querySelector('#go').disabled = true;
              document.querySelector('#note').textContent = '请求失败';
            }
            if (data.mode === 'busy') ul.setAttribute('aria-busy', 'true');
            if (['inline','busy','auto','changed'].includes(data.mode)) document.querySelector('#note').textContent = '查询失败，请重试';
            if (data.mode === 'toast') {
              const message = document.createElement('div');
              message.className = 'el-message';
              message.textContent = '请求失败';
              document.body.appendChild(message);
              setTimeout(() => message.remove(), 100);
            }
            if (data.mode === 'clear') ul.textContent = '';
          } else {
            ul.innerHTML = '<li><span>' + data.data[0].name + '</span></li>';
          }
        }
        document.querySelector('#go').onclick = search;
        search();
        </script>""")
    endpoint = "GET /api/items"
    query = dict(id="q", op="query", route=route, label="Search", api=endpoint, evidence=[])
    graph = dict(functions=[query], edges=[], collections={route: dict(endpoint=endpoint, items="data")})
    bindings = {"q": dict(entry="go", buttons={"go": dict(action=dict(click="#go"))},
                          search=[dict(key="name", selector="#keyword")])}
    models = infer_fixtures(graph, bindings)
    normal, _, failure = plan_rules(graph)
    cases = [compile_plan(dict(normal, id="control"), {"q": query}, bindings, models)]
    for mode in ["silent", "inline", "toast", "clear", "wrong", "auto", "busy", "disabled", "changed"]:
        case = compile_plan(dict(failure, id=mode), {"q": query}, bindings, models)
        step = case["scenario"]["steps"][1]
        step["respond"][0]["body"] = {"mode": mode}
        if mode == "wrong":
            step["checks"][0]["queryFields"]["name"] = "missing"
        cases.append(case)
    explore(skill_root, tmp_path, base, route, cases, step_evidence=True)
    report = json.loads((tmp_path / "out/report.json").read_text())
    data = summarize(graph, {route: cases}, report, [], tmp_path, {c["id"]: "control" for c in cases[1:]})
    by_id = {r["id"]: r for r in data["results"]}
    assert not writes
    assert {k: v["status"] for k, v in by_id.items()} == {
        "control": "pass", "silent": "candidate", "inline": "pass", "toast": "pass", "clear": "candidate",
        "wrong": "inconclusive", "auto": "pass", "busy": "candidate", "disabled": "candidate",
        "changed": "candidate"}
    # Clearing rows passes the stale-result assertion but still hides the HTTP failure.
    assert data["uxChecks"]["promoted"] == ["clear"]
    assert [c["check"] for c in by_id["clear"]["failed"]] == [{"ux": "silent-failure"}]
    assert by_id["changed"]["trace"]["failureWindow"]["matched"] == [True, False, False, False]
    assert by_id["changed"]["failed"][0]["check"] == {"repeatedSearchFields": endpoint}
    assert by_id["disabled"]["failed"][0]["check"] == {"retryAvailable": True}
    assert by_id["disabled"]["trace"]["failureWindow"]["retryBlocked"] == "disabled"
    assert not any(r["step"] == 2 for r in by_id["disabled"]["trace"]["requests"])
    assert by_id["auto"]["trace"]["failureWindow"]["attempts"] == 4
    assert by_id["busy"]["failed"][0]["check"] == {"loadingAfterFailure": True}
    assert by_id["silent"]["failed"][0]["actual"] == {"retained": True, "feedback": False}
    assert data["searchTiming"] == {"ordered": 1, "failureRetry": 8}
    perf = json.loads((tmp_path / "out/performance.json").read_text())
    assert perf["reusedStepShots"] > 0 and perf["omittedSnapshots"] > 0


def test_ux_observes_model_steps_without_extra_actions(skill_root, tmp_path, site, monkeypatch):
    from scripts.function_pipeline import compile_plan, summarize, validate_grounding

    base, writes = site
    route = "/model.html"
    monkeypatch.setitem(PAGES, route, """
        <button id="open">open</button>
        <div role="dialog"><input id="name"><button id="save">save</button>
          <button id="cancel">cancel</button></div>
        <div id="status"></div>
        <script>
        const form = document.querySelector('[role=dialog]');
        const nameField = document.querySelector('#name');
        const saveButton = document.querySelector('#save');
        document.querySelector('#open').onclick = () => form.hidden = false;
        document.querySelector('#cancel').onclick = () => form.hidden = true;
        saveButton.onclick = async () => {
          saveButton.disabled = true;
          form.setAttribute('aria-busy', 'true');
          const res = await fetch('/api/submit', {method:'POST', body:JSON.stringify({name:nameField.value})});
          const data = await res.json();
          if (data.mode === 'good') {
            saveButton.disabled = false;
            form.removeAttribute('aria-busy');
            document.querySelector('#status').textContent = '保存失败，请重试';
            return;
          }
          nameField.value = '';
          if (data.mode === 'false') {
            for (let i=0; i<2; i++) {
              const el = document.createElement('div');
              el.className = 'el-message';
              el.textContent = '保存成功';
              document.body.appendChild(el);
            }
          }
        };
        </script>""")
    endpoint = "POST /api/submit"
    node = dict(id="edit", op="update", route=route, api=endpoint)
    selector = dict(selector="#name", visible=True)
    cases = []
    for mode in ("good", "silent", "false", "cancel"):
        cancel = mode == "cancel"
        outcomes = ["cancel", "open"] if cancel else ["open", "failure"]
        plan = dict(id=mode, ground=True, hypothesis="custom form test",
                    steps=[dict(function="edit", outcome=o) for o in outcomes])
        fill = dict(fill=["#name", "my-test-draft-723"])
        if cancel:
            reply = [dict(actions=[fill, dict(click="#cancel")], checks=[dict(selector="#name", visible=False)]),
                     dict(actions=[dict(click="#open")], checks=[selector])]
        else:
            reply = [dict(actions=[fill], checks=[selector]),
                     dict(actions=[dict(click="#save")],
                          respond=[dict(endpoint=endpoint, required=True, status=500, body=dict(mode=mode))],
                          checks=[dict(request=endpoint, status=500), selector])]
        case = compile_plan(plan, {"edit": node}, {"edit": {}}, {}, reply)
        validate_grounding(plan, case, {"edit": node})
        cases.append(case)
    explore(skill_root, tmp_path, base, route, cases, step_evidence=True)
    report = json.loads((tmp_path / "out/report.json").read_text())
    result = summarize(dict(functions=[node], edges=[]), {route: cases}, report, [], tmp_path)
    assert not writes
    observed = {o["id"]: set(o["signals"]) for o in result["uxChecks"]["observations"]}
    assert observed == {"silent": {"silent-failure", "busy", "disabled", "draft-lost"},
                        "false": {"false-success", "duplicate-notice", "busy", "disabled", "draft-lost"},
                        "cancel": {"cancel-leak"}}
    assert result["counts"] == {"pass": 1, "candidate": 3}
    assert "my-test-draft-723" not in json.dumps(result)
    assert all(len(r["trace"]["checkpoints"]) == 2 for r in result["results"])


def test_edited_retry_distinguishes_late_write_missing_field_and_bad_setup(skill_root, tmp_path, site, monkeypatch):
    from scripts.function_pipeline import compile_plan, infer_fixtures, plan_rules, summarize

    base, writes = site
    route = "/recover.html"
    monkeypatch.setitem(API, "/api/items", {"data": [{"id": 1, "name": "original"}]})
    monkeypatch.setitem(PAGES, route, """
      <button id="edit">edit</button>
      <div role="dialog" hidden><input id="field"><button id="save">save</button></div>
      <script>
      const dialog = document.querySelector('[role=dialog]');
      const field = document.querySelector('#field');
      const load = async () => (await (await fetch('/api/items')).json()).data[0].name;
      load();
      document.querySelector('#edit').onclick = async () => {
        field.value = await load();
        dialog.hidden = false;
      };
      const send = (body) => fetch('/api/items/1', {method:'PUT', body:JSON.stringify(body)});
      document.querySelector('#save').onclick = async () => {
        const data = {name:field.value};
        const r = await send(data);
        if (r.ok) { dialog.hidden = true; return; }
        const {mode} = await r.json();
        if (mode === 'late') setTimeout(() => send(data), 1200);
        if (mode === 'missing') setTimeout(() => send({0:'x', 1:'y'}), 1200);
        if (mode === 'clear') field.value = '';
      };
      </script>""")
    node = dict(id="update", route=route, op="update", label="edit", entity="item",
                api="PUT /api/items/{}", apis=["PUT /api/items/{}"], editField="form.name")
    graph = dict(functions=[node], edges=[], collections={route: dict(endpoint="GET /api/items", items="data")})
    bindings = dict(update=dict(entry="edit", cancel="cancel", submit="save", submitCloses=True,
                                inputs=[dict(field="form.name", selector="#field")],
                                buttons={k: dict(action=dict(click="#"+k)) for k in ("edit", "save")}))
    model = infer_fixtures(graph, bindings)
    plan = next(p for p in plan_rules(graph) if p["kind"] == "edit-recovery")
    cases = []
    for mode in ("normal", "late", "missing", "clear", "wrong"):
        case = compile_plan(dict(plan, id=mode), {"update": node}, bindings, model)
        failed = case["scenario"]["steps"][1]
        failed["respond"][0]["body"] = {"mode": mode}
        if mode == "wrong":
            failed["checks"][0]["bodyFields"]["name"] = "not-actually-submitted"
        cases.append(case)
    explore(skill_root, tmp_path, base, route, cases, step_evidence=True)
    report = json.loads((tmp_path / "out/report.json").read_text())
    data = summarize(graph, {route: cases}, report, [], tmp_path)
    rows = {r["id"]: r for r in data["results"]}
    assert not writes
    assert rows["normal"]["status"] == "pass"
    assert rows["wrong"]["status"] == "inconclusive"
    assert rows["clear"]["trace"]["checkpoints"][1]["uxChecks"]["draft-lost"]
    assert rows["late"]["status"] == rows["missing"]["status"] == "candidate"
    assert rows["late"]["editRecovery"] == dict(writes=["B", "A"], readBack="UX-edit-731")
    assert rows["missing"]["editRecovery"] == dict(writes=["B", "missing"], readBack="UX-edit-732")
    assert any(r.get("indexedKeys") and r["status"] == 400 for r in rows["missing"]["trace"]["requests"])


def test_lean_boot_replays_public_images_and_exact_failed_external_get(skill_root, tmp_path, site, monkeypatch):
    from conftest import TINY_PNG
    from collections import Counter
    base, writes = site
    requests = Counter()

    class External(BaseHTTPRequestHandler):
        def do_GET(self):
            requests[self.path] += 1
            if self.path == "/offline":
                self.close_connection = True
                return
            if self.path in ("/redirect", "/transient"):
                self.send_response(302)
                if self.path == "/transient":
                    self.send_header("Cache-Control", "private, no-store")
                self.send_header("Location", "/actual" + self.path)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            if self.path == "/private":
                self.send_header("Cache-Control", "private")
            self.end_headers()
            self.wfile.write(TINY_PNG)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), External)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ext = f"http://127.0.0.1:{server.server_port}"
    route = "/cache.html"
    monkeypatch.setitem(PAGES, route, f"""
      <img src="{ext}/public"><img src="{ext}/private">
      <img src="{ext}/redirect"><img src="{ext}/transient">
      <button id="go" onclick="fetch('{ext}/offline?new').catch(()=>0)">Go</button>
      <script>
        if (localStorage.getItem('account') === 'tester') document.body.id = 'ready';
        fetch('{ext}/offline').catch(()=>0);
      </script>""")
    step = dict(function="go", outcome="open", respond=[], checks=[dict(selector="#ready", visible=True)])
    case = dict(source="function", id="boot", scenario=dict(steps=[step]),
                actions=[dict(begin=0), dict(click="#go"), dict(checkpoint=0)])
    try:
        rows, _ = explore(skill_root, tmp_path, base, route, [case], step_evidence=True,
                          login=dict(url=base+"/login", steps=[dict(storage=dict(account="tester"))]))
    finally:
        server.shutdown()
        server.server_close()
    trace = rows["function:boot"]["trace"]
    assert trace["checkpoints"][0]["checks"][0]["ok"]
    assert any(r.get("via") == "recorded-failure" for r in trace["requests"])
    assert [r["message"] for r in trace["blocked"]] == ["unmatched request"]
    assert requests["/public"] == 1 and requests["/private"] >= 3 and not requests["/offline?new"]
    assert requests["/redirect"] == requests["/actual/redirect"] == 1
    assert requests["/transient"] == requests["/actual/transient"] >= 3
    assert not writes


@pytest.mark.parametrize("mismatch", [False, True])
def test_shared_action_rechecks_failed_groups_in_isolation(skill_root, tmp_path, site, mismatch):
    base, writes = site
    route = "/save.html"
    def case(name, selector, visible):
        return dict(id=name, source="function",
                    actions=[dict(begin=0), dict(click="#save"), dict(checkpoint=0),
                             dict(begin=1), dict(checkpoint=1)],
                    scenario=dict(budgetGroup=name,
                                  fixture=dict(list="GET /api/items", inferred=True, items="data", queryOnly=True),
                                  steps=[dict(function="save", outcome="success",
                                              respond=[dict(endpoint="POST /api/submit", required=True, status=200)],
                                              checks=[dict(request="POST /api/submit", status=200)]),
                                         dict(function=name, outcome="visible" if visible else "hidden", respond=[],
                                              checks=[dict(selector=selector, visible=visible)])]))
    cases = [case("label", "#msg", True), case("missing", "#unknown", mismatch)]
    rows, states = explore(skill_root, tmp_path, base, route, cases, step_evidence=True, profile=True,
                           adaptive_paths=dict(risks={"label": "R06", "missing": "R08"}, triggers=[], limit=0))
    assert not writes
    stats = json.loads((tmp_path / "out/performance.json").read_text())
    profile = json.loads((tmp_path / "out/timing.json").read_text())
    assert len(profile["opens"]) == stats["opens"]
    assert sum(profile["phases"].values()) == pytest.approx(profile["slotMs"])
    assert all(profile["phases"][name] > 0 for name in ("navigation", "click", "assertions", "stepImage"))
    assert len([o for o in profile["opens"] if o["type"] == "scenario"]) == (3 if mismatch else 1)
    group, = stats["prefixGroups"]
    assert group["savedOpens"] == (0 if mismatch else 1)
    assert bool(group.get("fallback")) == mismatch
    for c in cases:
        row = rows["function:" + c["id"]]
        assert not row["actionErrors"]
        trace = row["trace"]
        point = trace["checkpoints"][-1]
        assert point["function"] == c["id"]
        check, = point["checks"]
        assert check["check"] == c["scenario"]["steps"][-1]["checks"][0]
        assert check["ok"] == (c["id"] == "label" or not mismatch)
        assert sum(e["key"] == "POST /api/submit" for e in trace["requests"]) == 1
        assert (tmp_path / "out/save_html" / point["image"]).exists()
    assert any(set(state["from"]) >= set(rows) for state in states.values())


def test_target_message_after_quiet_click(skill_root, tmp_path, site, monkeypatch):
    base, _ = site
    route = '/later.html'
    monkeypatch.setitem(PAGES,route,"""<button id="send">send</button><p id="count"></p>
    <script>
    let clicks=0;
    send.onclick=()=>{count.innerText=String(++clicks);setTimeout(()=>{
      const t=document.createElement('div');t.className="el-message";t.textContent="finished";
      document.body.appendChild(t);
    },1100);};
    </script>""")
    cfg,inv,cands = [tmp_path/(name+'.json') for name in ('cfg','inv','candidates')]
    cfg.write_text(json.dumps(dict(base=base,pages=[route])))
    inv.write_text(json.dumps(dict(units=[dict(id='u1',kind='message',observable='text',text='finished')])))
    cands.write_text(json.dumps({route:[dict(id='delayed',target='u1',actions=[dict(click='#send')])]}))
    subprocess.run(['node','tools/explore.js','--config',cfg,'--inventory',inv,'--no-checklist','--fast',
                    '--light-explore','--candidates',cands,'--out',tmp_path/'out'],cwd=skill_root,check=True)
    report = json.loads((tmp_path/'out/report.json').read_text())[0]
    candidate = report['candidates'][0]
    assert candidate['targetReached'] and 0 < candidate['messageWaitMs'] <= 1200
    assert any('1' in state['text'] and 'finished' in state['messages'] for state in report['states'])


def test_first_control_after_quiet_startup(skill_root, tmp_path, site, monkeypatch):
    base, _ = site
    route = '/late-start.html'
    monkeypatch.setitem(PAGES, route, """<p id="splash">Starting</p>
    <button id="start" hidden>start</button><button id="ready">ready</button>
    <script>
    let clicks=0;
    document.querySelector('#start').onclick=()=>splash.textContent='clicked '+(++clicks);
    document.querySelector('#ready').onclick=()=>splash.textContent='ready '+(++clicks);
    setTimeout(()=>document.querySelector('#start').hidden=false,1100);
    </script>""")
    cfg = tmp_path/'cfg.json'
    cfg.write_text(json.dumps(dict(base=base, pages=[route])))
    cands = tmp_path/'candidates.json'
    cands.write_text(json.dumps({route:[dict(id=k,actions=[dict(click='#'+k)]) for k in ('start','ready')]}))
    subprocess.run(['node','tools/explore.js','--config',cfg,'--no-checklist','--fast','--no-freeze',
                    '--light-explore','--candidates',cands,'--out',tmp_path/'out'],cwd=skill_root,check=True)
    report = json.loads((tmp_path/'out/report.json').read_text())[0]
    delayed, ready = report['candidates']
    assert not delayed['actionErrors'] and not ready['actionErrors']
    assert 0 < delayed['firstControlWaitMs'] <= 1200
    assert 'firstControlWaitMs' not in ready
    assert any('clicked 1' in s['text'] for s in report['states'])
    assert any('ready 1' in s['text'] for s in report['states'])


def test_shared_timeout_keeps_two_independent_observations(skill_root, tmp_path, site, monkeypatch):
    base, _ = site
    route = '/deadline.html'
    monkeypatch.setitem(PAGES, route, """<p id="statusText">Waiting for the list</p>
    <script>
    fetch('/api/slow', {signal: AbortSignal.timeout(5000)})
      .then(() => statusText.textContent='Loaded')
      .catch(() => {
        statusText.textContent='Time limit reached';
        const m=document.createElement('div');
        m.className='el-message'; m.textContent='Retry the request';
        document.body.appendChild(m);
        setTimeout(()=>{throw Error('late-only-error')}, 100);
      });
    fetch('/api/other');
    </script>""")
    cfg = tmp_path/'cfg.json'
    cfg.write_text(json.dumps(dict(base=base,pages=[route],settle=300)))
    cmd = ['node','tools/explore.js','--config',cfg,'--fast','--risk-order','--block-writes',
           '--jobs','4','--cache-dir',tmp_path/'cache']
    subprocess.run([*cmd,'--no-checklist','--out',tmp_path/'seed'],cwd=skill_root,check=True)
    probes = []
    for label,flags in [('control',[]),('shared',['--share-timeouts'])]:
        out = tmp_path/label
        subprocess.run([*cmd,*flags,'--out',out],cwd=skill_root,check=True)
        report = json.loads((out/'report.json').read_text())[0]
        stats = json.loads((out/'performance.json').read_text())
        probes.append((report,stats))
        assert report['stable'] and stats['reused']==[route]
        candidates = {c['id']:c for c in report['candidates']}
        wait = candidates['pending GET /api/slow']
        timeout = candidates['timeout GET /api/slow']
        assert timeout['timedOutAfter']==5000 and 'timedOutAfter' not in wait
        assert candidates['timeout GET /api/other']['timedOutAfter'] is None
        states = {s['id']:s for s in report['states']}
        before, after = [states[c['outcome'].split(':')[1]] for c in (wait,timeout)]
        assert 'Waiting' in before['text'] and 'Time limit reached' in after['text']
        assert not before['errors'] and any('late-only-error' in msg for msg in after['errors'])
        assert 'Retry the request' in after['messages'] and not before['messages']
        for state in (before,after):
            for ext in ('.png','.html'):
                assert (out/'deadline_html'/(state['id']+ext)).stat().st_size>0
    (a,x),(b,y) = probes
    assert a['candidates']==b['candidates']
    assert [s['hash'] for s in a['states']]==[s['hash'] for s in b['states']]
    assert x['opens']-y['opens']==y['sharedTimeouts']==2


def test_shared_timeout_skips_incomplete_replay(skill_root, tmp_path, site, monkeypatch):
    base, _ = site
    route = '/missing-recording.html'
    # Only the first recording omits a background request. Rendered text is
    # identical in both stability probes, even though they still hit the server.
    first = [True]

    def page():
        extra = '' if first and first.pop() else "fetch('/api/other');"
        return f"""<p>Ready</p><script>fetch('/api/slow');{extra}</script>"""

    monkeypatch.setitem(PAGES, route, page)
    cfg = tmp_path/'cfg.json'
    cfg.write_text(json.dumps(dict(base=base,pages=[route],settle=300)))
    cmd = ['node','tools/explore.js','--config',cfg,'--fast','--block-writes',
           '--jobs','4','--cache-dir',tmp_path/'cache']
    subprocess.run([*cmd,'--no-checklist','--out',tmp_path/'seed'],cwd=skill_root,check=True)
    out = tmp_path/'probes'
    subprocess.run([*cmd,'--share-timeouts','--out',out],cwd=skill_root,check=True)
    report, = json.loads((out/'report.json').read_text())
    stats = json.loads((out/'performance.json').read_text())
    assert report['stable'] and stats['reused']==[route]
    assert not stats.get('sharedTimeouts')
    assert stats['timeoutFallbacks']=={route:'incomplete-replay'}
    assert stats['opens']==len(report['candidates'])
    assert {c['mutation'] for c in report['candidates']} >= {'pending','timeout'}


def test_conflicting_small_batch_runs_each_field_with_evidence(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route='/conflict.html'
    monkeypatch.setitem(PAGES,route,"""<p id="out">Loading</p>
<script>
fetch('/api/wide').then(r=>r.json()).then(({data})=>{
  const fields = data.flatMap(Object.values).filter(x=>x.length>100);
  if (fields.length>1) throw Error('batch conflict');
  out.textContent=Object.values(data[0]).map(s=>s.slice(0,8)).join(' ');
  if(data[0].b.length>100) throw Error('single field');
});
</script>""")
    monkeypatch.setitem(API,'/api/wide',{'data':[dict(zip('abcd','1234')) for _ in range(4)]})
    batch=[{'id':'long '+field,'source':'shape','kind':'shape-long','endpoint':'GET /api/wide',
            'set':[{'path':'data.0.'+field,'value':field*140}]} for field in 'abcd']
    (tmp_path/'cfg.json').write_text(json.dumps(dict(base=base,settle=300,pages=[route])))
    (tmp_path/'fields.json').write_text(json.dumps({route:batch}))
    cmd=['node','tools/explore.js','--fast','--config',tmp_path/'cfg.json','--no-checklist',
         '--jobs','4','--candidates',tmp_path/'fields.json','--cache-dir',tmp_path/'cache']
    results=[]
    for label,flags in [('ordinary',[]),('bounded',['--bounded-screening'])]:
        out=tmp_path/label
        subprocess.run([*cmd,'--out',out,*flags],cwd=skill_root,check=True)
        page,=json.loads((out/'report.json').read_text())
        perf=json.loads((out/'performance.json').read_text())
        results.append((page,perf))
        assert page['stable'] and not writes
        for c in page['candidates']:
            assert not c['actionErrors'] and c['outcome'].startswith('new:')
            sid=c['outcome'].split(':')[1]
            s=next(s for s in page['states'] if s['id']==sid)
            assert any('single field' in e for e in s['errors'])==(c['id']=='shape:long b')
            assert not any('batch conflict' in e for e in s['errors'])
            for ext in ['html','png']:
                assert (out/'conflict_html'/f'{sid}.{ext}').stat().st_size>0
    (a,first),(b,last)=results
    assert 'directFields' not in first and last['directFields']==[['shape:long '+f for f in 'abcd']]
    assert a['candidates']==b['candidates'] and last['opens']==5


def test_probe_recovers_invalid_session_and_rejects_empty_reference(skill_root,tmp_path,site,monkeypatch):
    base,_=site
    route='/probe'
    calls=[]
    monkeypatch.setitem(PAGES,'/start',lambda: calls.append('login') or '<p>login</p>')
    monkeypatch.setitem(PAGES,route,"""<script>
    if(localStorage.getItem('demo')==='ready')
      document.write('<p data-u="u1">Present</p>');
    </script>""")
    cfg={'base':base,'login':{'url':base+'/start','steps':[{'storage':{'demo':'ready'}}],'wait':100},
         'settle':200}
    def write(name,data):
        file=tmp_path/name
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps(data))
        return str(file)
    write('probe/report.json',dict(route=route,stable=True,finalUrl=base+route,baselineUnits=['u1']))
    write('probe/seeds.json',{'GET /api/items':{'body':API['/api/items'],'status':200}})
    dest=tmp_path/'result.json'
    command=['node','tools/click-probe.js','--config',write('cfg.json',cfg),'--root',tmp_path,
             '--graph',write('graph.json',{'pages':{route:{'components':[],'endpoints':{}}}}),
             '--inventory',write('inventory.json',{'units':[]}), '--run',tmp_path,
             '--out',dest,'--fast','--cache-dir',tmp_path]
    def run(storage):
        upstream={'cookies':[],'origins':[{'origin':base,'localStorage':[{'name':'demo','value':storage}]}]}
        subprocess.run(['node','-e',"""
          const {sessionPath}=require('./tools/session-cache');
          const cfg=JSON.parse(process.argv[2]);
          require('fs').writeFileSync(sessionPath(process.argv[1],cfg,true),process.argv[3],{mode:0o600});
        """,tmp_path,json.dumps(cfg),json.dumps(upstream)],cwd=skill_root,check=True)
        subprocess.run(command,cwd=skill_root,check=True,timeout=90)
        return json.loads(dest.read_text())['pages'][route]
    assert run('ready')['healthy'] and not calls
    assert run('stale')['healthy'] and calls==['login']
    monkeypatch.setitem(PAGES,route,'<p>no units</p>')
    page=run('ready')
    assert not page['healthy'] and not page['unitsAtStart']
    assert calls==['login','login']


def test_inject_at_final_action_even_when_an_earlier_step_uses_same_endpoint(
    skill_root, tmp_path, site, monkeypatch
):
    base, writes = site
    route = '/followup'
    monkeypatch.setitem(PAGES, route, """
      <p data-u="u1">Ready</p>
      <button id="load" onclick="prepare()">Prepare</button>
      <button id="save" disabled onclick="commit()">Save</button>
      <div id="report"></div>
      <script>
      async function prepare(){
        await fetch('/api/items');
        await fetch('/api/rows');
        const r=await fetch('/api/submit',{method:'POST'});
        if(r.ok){save.disabled=false;report.textContent='loaded'}
      }
      async function commit(){
        const r=await fetch('/api/submit',{method:'POST'});
        report.innerHTML=r.ok?'<p data-u="u2">Saved</p>':'<p data-u="u3">Save failed</p>';
      }
      </script>""")
    config=tmp_path/'config.json'
    config.write_text(json.dumps({'base':base,'settle':400}))
    candidates=tmp_path/'inputs.json'
    candidates.write_text(json.dumps({route:[dict(id='save',source='click',kind='click',
                        actions=[dict(click='#load'),dict(click='#save')])]}))
    out=tmp_path/'out'
    subprocess.run(['node','tools/explore.js','--config',config,'--pages',route,'--out',out,
                    '--fast','--no-freeze','--no-checklist','--candidates',candidates,'--block-writes',
                    '--action-followups'],cwd=skill_root,check=True,timeout=120)
    page,=json.loads((out/'report.json').read_text())
    got={c['id']:c for c in page['candidates']}
    assert not writes
    assert 'u2' in got['click:save']['units']
    c=got['click:save then http500 POST /api/submit']
    assert not c['actionErrors'] and c['controlId']=='click:save'
    assert c['followup']==dict(step=2,recorded=False,key='POST /api/submit',applied=True)
    assert 'u3' in c['units'] and 'u2' not in c['units']
    assert got['click:save then http500 GET /api/items']['followup']['step']==1


def test_concurrent_nulls_do_not_change_shot_numbers_or_double_open(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route='/nulls'
    monkeypatch.setitem(PAGES,route,"""<p id="out" data-u="u1">Loading</p>
<script>
fetch('/api/input').then(r=>r.json()).then(({data})=>{
  out.textContent=data.map(row=>Object.values(row).map(s=>s===null?'MISSING':s.slice(0,8)).join(' ')).join('|');
});
</script>""")
    monkeypatch.setitem(API,'/api/input',{'data':[dict(zip('abcd','1234')) for _ in range(3)]})
    batch=[dict(id=field,source='shape',kind='shape-null' if field in 'ad' else 'shape-long',
                endpoint='GET /api/input',set=[dict(path='data.0.'+field,value=None if field in 'ad' else field*140)])
           for field in 'abcd']
    (tmp_path/'cfg.json').write_text(json.dumps(dict(base=base,settle=300,pages=[route])))
    (tmp_path/'fields.json').write_text(json.dumps({route:batch}))
    cmd=['node','tools/explore.js','--fast','--config',tmp_path/'cfg.json','--no-checklist','--risk-order',
         '--jobs','3','--candidates',tmp_path/'fields.json','--cache-dir',tmp_path/'cache','--profile-render']
    results=[]
    for label,flags in [('normal',[]),('overlap',['--overlap-screening'])]:
        out=tmp_path/label
        subprocess.run([*cmd,*flags,'--out',out],cwd=skill_root,check=True,timeout=100)
        page,=json.loads((out/'report.json').read_text())
        stats=json.loads((out/'performance.json').read_text())
        timing=json.loads((out/'timing.json').read_text())
        opens={r['shot']:r for r in timing['opens'] if r['shot']}
        assert len([r for r in timing['opens'] if r['shot']=='c01'])==1
        assert stats['peak']<=3
        if flags:
            assert stats['overlappedFields']=={route:['shape:a']}
            assert opens['c01']['startMs']<opens['g01']['startMs']+opens['g01']['elapsedMs']
        assert page['stable'] and not writes
        for s in page['states']:
            for suffix in ('png','html'):
                assert (out/'nulls'/f"{s['id']}.{suffix}").stat().st_size
        results.append([(c['id'],c['outcome']) for c in page['candidates']])
    assert results[0]==results[1]


def test_concurrent_watch_only_reuses_unchanged_baselines(skill_root, tmp_path, site, monkeypatch):
    base, _ = site
    cfg, inv = tmp_path/'cfg.json', tmp_path/'inv.json'
    cfg.write_text(json.dumps(dict(base=base,settle=300)))
    inv.write_text(json.dumps(dict(units=[dict(id='u1',kind='message',observable='text',text='ready')])))
    route='/watch.html'
    html='<p data-u="u1" id="clock">ready</p>'
    for label,jobs,extra in [('static',2,''),('serial',1,''),('dynamic',2,
            '<script>setTimeout(()=>document.getElementById("clock").innerText="later",3500)</script>')]:
        monkeypatch.setitem(PAGES,route,html+extra)
        dest=tmp_path/label
        subprocess.run(['node','tools/explore.js','--config',cfg,'--inventory',inv,'--pages',route,
                        '--out',dest,'--jobs',str(jobs),'--fast','--no-checklist','--parallel-watch',
                        '--profile-render'],cwd=skill_root,check=True)
        p,=json.loads((dest/'report.json').read_text())
        perf=json.loads((dest/'performance.json').read_text())
        assert p['stable'] and p['states'][0]['frozen']['bytes']>0
        assert bool(p['selfChanging'])==(label=='dynamic')
        assert perf.get('watchedBaselines',[])==([route] if label=='static' else [])
        assert perf['opens']=={'static':3,'serial':4,'dynamic':5}[label]
        assert perf['peak']<=jobs


def test_repeated_error_burst_retains_screenshot_and_does_not_cut_off_recovery(skill_root,tmp_path,site,monkeypatch):
    base,_=site
    route='/burst.html'
    monkeypatch.setitem(PAGES,route,"""<main id="task">Read items</main><script>
    (async () => {
      let count=0, recovered=false;
      while (!recovered && count < 1500) {
        const r = await (await fetch('/api/items')).json();
        if (r.data && r.data[0].name && r.code!==null) return;
        count++;
        if (count===1 && r.data && !r.data[0].name) setTimeout(() => {
          recovered=true;
          document.getElementById('task').innerText='Restored by timer';
        }, 800);
        if (count===1) document.getElementById('task').innerHTML =
          '<div role="alert">Operation failed</div>'.repeat(5);
        if (r.code===null && count===16) {
          document.getElementById('task').innerText='Recovered';
          return;
        }
      }
    })();
    </script>""")
    cfg=tmp_path/'config.json'
    cfg.write_text(json.dumps(dict(base=base,settle=300)))
    cand=tmp_path/'items.json'
    cand.write_text(json.dumps({route:[dict(id=k,source='shape',kind='shape-null',
        endpoint='GET /api/items',set=[dict(path=k,value=None)]) for k in ['data','code','data.0.name']]}))
    out=tmp_path/'out'
    subprocess.run(['node','tools/explore.js','--config',cfg,'--pages',route,'--out',out,
        '--fast','--no-checklist','--candidates',cand,'--light-explore','--stop-repeated-errors'],
        cwd=skill_root,check=True,timeout=90)
    report,=json.loads((out/'report.json').read_text())
    cases={c['id']:c for c in report['candidates']}
    early=cases['shape:data']['requestActivity']
    assert early['endedOnBurst'] and early['burstReason']=='repeated-error-toast' and 40<=early['count']<1500
    states={cause:s for s in report['states'] for cause in s['from']}
    state=states['shape:data']
    assert any(p['check']=='repeated-error-toast' for p in state['problems'])
    for ext in ('png','html'):
        assert next(out.glob('*/'+state['id']+'.'+ext)).stat().st_size>0
    assert not cases['shape:code']['requestActivity']['endedOnBurst']
    assert 'Recovered' in states['shape:code']['text']

    assert not cases['shape:data.0.name']['requestActivity']['endedOnBurst']
    assert 'Restored by timer' in states['shape:data.0.name']['text']


def test_mutated_image_splash_waits_for_text_within_existing_deadline(skill_root,tmp_path,site,monkeypatch):
    base,_=site
    route='/unavailable.html'
    monkeypatch.setitem(PAGES,route,"""<main id="task"></main><script>
    fetch('/api/items').then(r=>r.json()).then(r=>{
       const box=document.getElementById('task');
       if (r.data) box.innerText='Choose a record';
       else {
         box.innerHTML='<svg width="24" height="24"></svg>';
         setTimeout(()=>box.insertAdjacentText('beforeend','Access unavailable'),1400);
       }
    });
    </script>""")
    cfg=tmp_path/'cfg.json'
    cfg.write_text(json.dumps(dict(base=base,settle=400)))
    cand=tmp_path/'candidates.json'
    cand.write_text(json.dumps({route:[dict(id='null',source='shape',kind='shape-null',
        endpoint='GET /api/items',set=[dict(path='data',value=None)])]}))
    out=tmp_path/'run'
    subprocess.run(['node','tools/explore.js','--config',cfg,'--pages',route,'--out',out,'--fast',
        '--no-checklist','--candidates',cand,'--light-explore'],cwd=skill_root,check=True,timeout=60)
    report,=json.loads((out/'report.json').read_text())
    state=next(s for s in report['states'] if 'shape:null' in s['from'])
    assert 'Access unavailable' in state['text']
    assert not any(p['check']=='blank' for p in state['problems'])


@pytest.mark.parametrize("offline", [False, True])
def test_step_evidence_only_reuses_complete_normal_recording(skill_root, tmp_path, site, monkeypatch, offline):
    base, writes = site
    route = "/partial.html"
    # A closed local port makes the startup GET fail without sending any data.
    import socket
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/api/start" if offline else "/api/rows"
        monkeypatch.setitem(PAGES, route, f"""
          <button id="go">Go</button>
          <script>fetch('{url}').catch(()=>0)</script>""")
        step = dict(function="go", outcome="open", respond=[], checks=[dict(selector="#go", visible=True)])
        case = dict(source="function", id="boot", scenario=dict(steps=[step]),
                    actions=[dict(begin=0), dict(click="#go"), dict(checkpoint=0)])
        cfg, candidates = tmp_path / "cfg.json", tmp_path / "input.json"
        cfg.write_text(json.dumps(dict(base=base, settle=300)))
        candidates.write_text(json.dumps({route: [case]}))
        cmd = ["node", "tools/explore.js", "--config", cfg, "--pages", route, "--fast",
               "--no-checklist", "--no-freeze", "--cache-dir", tmp_path / "cache"]
        for name in ("normal", "repeat", "steps"):
            out = tmp_path / name
            flags = ["--step-evidence", "--candidates", candidates] if name == "steps" else []
            subprocess.run([*cmd, "--out", out, *flags], cwd=skill_root, check=True, capture_output=True)
            reused = json.loads((out / "performance.json").read_text())["reused"]
            assert reused == ([route] if name == "repeat" or (name == "steps" and not offline) else [])
        trace = json.loads((out / "report.json").read_text())[0]["candidates"][0]["trace"]
        assert not trace["blocked"] and not writes
        assert any(r.get("via") == "recorded-failure" for r in trace["requests"]) == offline


def test_step_evidence_keeps_trace_without_freezing_optional_html(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route = "/incomplete.html"
    monkeypatch.setitem(PAGES, route, """
      <button id="go">Go</button><div id="state">opened</div>
      <script>go.onclick = () => state.textContent = 'changed';</script>""")
    endpoint = "GET /api/items"
    step = dict(function="go", outcome="selected", respond=[dict(endpoint=endpoint, required=True)],
                checks=[dict(selector="#state", visible=True)])
    case = dict(source="function", id="incomplete", scenario=dict(steps=[step]),
                actions=[dict(begin=0), dict(click="#go"), dict(checkpoint=0)])
    cfg, candidates, out = tmp_path / "cfg.json", tmp_path / "input.json", tmp_path / "out"
    cfg.write_text(json.dumps(dict(base=base, settle=300)))
    candidates.write_text(json.dumps({route: [case]}))
    subprocess.run(["node", "tools/explore.js", "--config", cfg, "--pages", route,
                    "--fast", "--no-checklist", "--step-evidence", "--out", out,
                    "--candidates", candidates], cwd=skill_root, check=True, capture_output=True)
    report, = json.loads((out / "report.json").read_text())
    row = report["candidates"][0]
    assert row["outcome"] == "new:c01" and row["trace"]["unused"] == [
        dict(step=0, endpoint=endpoint, reason="target request not observed at step 1")]
    assert not (out / "incomplete_html" / "c01.html").exists()
    assert json.loads((out / "performance.json").read_text())["omittedSnapshots"] == 1
    assert writes == []


def test_mock_creation_fills_only_empty_required_choice_groups(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route = '/choice.html'
    monkeypatch.setitem(PAGES, route, """
    <div role="dialog">
      <input id="name">
      <div class="el-form-item is-required"><div class="el-checkbox-group">
        <label class="el-checkbox is-disabled"><input type="checkbox" disabled>Disabled</label>
        <label class="el-checkbox"><input id="a" type="checkbox" hidden>First</label>
        <label class="el-checkbox"><input id="b" type="checkbox">Second</label>
      </div></div>
      <div class="ant-form-item"><div class="ant-form-item-required">Required</div>
        <div class="ant-checkbox-group">
          <label><input id="c" type="checkbox">One</label>
          <label><input id="d" type="checkbox" checked>Two</label>
        </div>
      </div>
      <div class="el-form-item is-required"><div class="el-checkbox-group">
        <label><input id="terms" type="checkbox">Accept terms</label>
      </div></div>
      <button id="submit" onclick="if(a.checked&&!b.checked&&!c.checked&&d.checked&&!terms.checked)
        fetch('/api/submit',{method:'POST'})">Create</button>
    </div>""")
    endpoint = 'POST /api/submit'
    step = dict(function='new', outcome='open', respond=[dict(endpoint=endpoint, status=200)],
                checks=[dict(request=endpoint, count=1)])
    cases = [dict(source='function', id=mode, scenario=dict(steps=[step]),
                  actions=[dict(begin=0), dict(editSubmit=dict(anchor='#name', submit=dict(click='#submit'),
                                                            creating=mode == 'create')), dict(checkpoint=0)])
             for mode in ('create', 'edit')]
    results, _ = explore(skill_root, tmp_path, base, route, cases)
    for mode, count in [('create', 1), ('edit', 0)]:
        result = results['function:' + mode]
        assert not result['actionErrors'] and not writes
        point = result['trace']['checkpoints'][0]
        assert point['checks'][0]['actual'] == count
        assert point['edit']['filled'].count('checkbox-group') == count


@pytest.mark.parametrize("shared", [True, False])
def test_background_read_only_exposes_repeat_if_it_closes_mask(skill_root, tmp_path, site, monkeypatch, shared):
    from scripts import function_exploration
    base, writes = site
    route = "/background.html"
    monkeypatch.setitem(PAGES, route, """
      <div role="dialog"><input id="name"><button id="send">Save</button></div>
      <div id="mask" hidden class="el-loading-mask" style="position:fixed;inset:0;z-index:99"></div>
      <script>
        fetch('/api/rows').then(() => { if (SHARED) mask.hidden = true; });
        send.onclick = () => {mask.hidden = false;fetch('/api/submit',{method:'POST'})};
      </script>""".replace('SHARED', 'true' if shared else 'false'))
    api = 'POST /api/submit'
    def make(variant):
        steps = [dict(function='save', outcome='pending',
                      respond=[dict(endpoint=api, pending=True, required=i == 0)],
                      checks=[dict(request=api, count=1-i)]) for i in range(2)]
        after = dict(click='#send', optional=True) if variant else dict(wait=600)
        return dict(id='retry' if variant else 'wait', source='function',
                    actions=[dict(begin=0), dict(editSubmit=dict(anchor='#name', submit=dict(click='#send'))),
                             dict(checkpoint=0), dict(begin=1), after, dict(checkpoint=1)],
                    scenario=dict(steps=steps, budgetGroup='wait'))
    cases = [make(False), make(True)]
    plans = [dict(id='wait', kind='single-submit'), dict(id='retry', kind='double-submit')]
    spec = function_exploration.prepare(plans, {route: cases}, 0, guard_release=True)
    results, _ = explore(skill_root, tmp_path, base, route, cases, adaptive_paths=spec[route], step_evidence=True)
    assert not writes
    assert results['function:retry']['trace']['checkpoints'][-1]['edit']['guard'] == 'loading-mask'
    for i in range(2):
        case = results['function:feedback-guard-retry-' + str(i)]
        trace = case['trace']
        assert not case['actionErrors'] and not trace['blocked'] and not trace['unused']
        read, = [r for r in trace['requests'] if r.get('releasedUnderMask')]
        assert read['step'] == -1 and read['finishedAtStep'] == 1
        assert trace['checkpoints'][-1]['checks'][0]['actual'] == int(shared and i)


def test_pending_writes_do_not_escape_on_close_or_timeout(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route = '/pending.html'
    monkeypatch.setitem(PAGES, route, """
      <button id="start">Save</button>
      <script>
      start.onclick = () => {
        const send = () => fetch('/api/submit', {method:'POST', keepalive:true});
        send().catch(send);
        fetch(new Request('/api/submit', {method:'POST', keepalive:true})).catch(send);
        const xhr = new XMLHttpRequest();
        xhr.open('POST','/api/submit');
        xhr.onerror = send;
        xhr.send();
      };
      </script>""")
    monkeypatch.setenv('EXPLORE_HANG_MS', '7000')
    step = dict(function='save', outcome='pending',
                respond=[dict(endpoint='POST /api/submit', pending=True, required=True)],
                checks=[dict(request='POST /api/submit', count=3)])
    cases = [dict(id=label, source='function', scenario=dict(steps=[step]),
                  actions=[dict(begin=0), dict(click='#start'), dict(wait=delay), dict(checkpoint=0)])
             for label,delay in [('normal', 250), ('timeout', 500000)]]
    rows, states = explore(skill_root, tmp_path, base, route, cases)
    normal = rows['function:normal']['trace']
    assert normal['checkpoints'][0]['checks'][0]['actual'] == 3
    assert [q['status'] for q in normal['requests']] == ['pending'] * 3
    sid = rows['function:timeout']['outcome'].split(':')[-1]
    assert any(item['check'] == 'unresponsive' for item in states[sid]['problems'])
    assert not writes


def test_null_response_return_to_login_keeps_one_finding(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route = '/profile.html'
    monkeypatch.setitem(PAGES, route, """
      <p>Profile</p><script>
      fetch('/api/items').then(r=>r.json()).then(({data})=>{
        if(data===null){
          location.hash='/login';
          document.body.innerHTML='<h1>Sign in</h1><div class="el-message">Unexpected null response</div>';
        }
      });
      </script>""")
    case = dict(id='missing', source='shape', kind='shape-null', endpoint='GET /api/items',
                set=[dict(path='data', value=None)])
    cfg, arguments = tmp_path/'config.json', tmp_path/'fields.json'
    cfg.write_text(json.dumps(dict(base=base, settle=300)))
    arguments.write_text(json.dumps({route: [case]}))
    out = tmp_path/'run'
    subprocess.run(['node','tools/explore.js','--config',cfg,'--pages',route,'--fast','--request-activity',
                    '--no-checklist','--candidates',arguments,'--out',out], cwd=skill_root, check=True,
                   capture_output=True)
    report, = json.loads((out/'report.json').read_text())
    assert not writes and report['stable']
    state, = [s for s in report['states'] if 'shape:missing' in s['from']]
    assert state['finalUrl'].endswith('#/login')
    problems = [p for p in state['problems'] if p['check']=='raw-value']
    assert len(problems)==1 and problems[0]['taskImpact']=='invalid-data-to-login'
    assert '登录' in problems[0]['detail'] and 'Unexpected null response' in problems[0]['detail']


def test_transition_pipeline_uses_only_click_evidence(skill_root, tmp_path, site, monkeypatch):
    from argparse import Namespace
    import sys
    from scripts._lib import load_json, write_json
    from scripts.state_sequences import run

    base, writes = site
    route = "/transitions.html"
    monkeypatch.setitem(PAGES, route, """
        <button id="a" onclick="panel.hidden=false">A</button>
        <div role="dialog" id="panel" hidden><input value="draft"><button id="b" onclick="send('x')">B</button>
        <button id="d" onclick="send(++n)">D</button></div>
        <button id="c" onclick="fetch('/api/items')">C</button>
        <script>let n=0; fetch('/api/items');
        function send(v){fetch('/api/submit',{method:'POST',body:JSON.stringify({v})})
          .then(r=>{if (r.ok) panel.hidden=true})}</script>""")
    # The only inputs are standard breadth candidates and their real replay reports.
    cfg = tmp_path / "config.explore.json"
    write_json(cfg, dict(base=base, pages=[route], settle=300))
    paths = ["a", "ab", "ad", "c"]
    clicks = tmp_path / "3-checklist/clicks.json"
    write_json(clicks, {route: [dict(id=p, source="click", kind="click",
                                     actions=[dict(click="#" + x) for x in p]) for p in paths]})
    subprocess.run(["node", "tools/explore.js", "--config", cfg, "--pages", route,
                    "--out", tmp_path / "5-render/clicks", "--fast", "--no-freeze", "--no-checklist",
                    "--action-followups", "--commit-evidence", "--candidates", clicks], cwd=skill_root, check=True)
    # The replay can start with a paused browser clock before a control has
    # mounted. Only advance before the first action, never repeat a click.
    monkeypatch.setitem(PAGES, route, PAGES[route] + """
        <script>const aButton=document.querySelector('#a');aButton.hidden=true;
        setTimeout(()=>aButton.hidden=false, 1100)</script>""")
    out = tmp_path / "sequences"
    run(Namespace(from_run=tmp_path, out=out, limit=0, jobs=4, stage="run", node_modules=None))
    results = load_json(out / "results.json")
    assert not writes
    assert results["counts"].get("candidate") == 1
    assert len(results["reviewGroups"]) == 1
    perf = load_json(out / "render/performance.json")
    cases = load_json(out / "candidates.json")[route]
    assert perf["overlappedTransitions"] == len(cases) and perf["peak"] <= 4
    report, = load_json(out / "render/report.json")
    assert [r["id"] for r in report["candidates"]] == ["transition:" + c["id"] for c in cases]
    assert all((out / "render/transitions_html" / cp["image"]).is_file()
               for row in report["candidates"] for cp in row["trace"]["checkpoints"])
    assert any(r.get("firstControlWaitMs") for r in load_json(out / "render/report.json")[0]["candidates"])
    edges = {e["id"]: e for e in load_json(out / "graph.json")["edges"]}
    issue, = [p for p in results["pairs"] if p["status"] == "candidate"]
    assert [edges[k]["action"]["click"] for k in issue["path"]] == ["#a", "#b", "#b"]
    assert any(p["status"] == "observed" and p["mode"] == "late" for p in results["pairs"])
    assert any(p["status"] == "observed" and p["mode"] == "pending"
               and edges[p["path"][-1]]["action"]["click"] == "#d" for p in results["pairs"])

    # The integrated path reads the same browser evidence without a function
    # graph or a business contract. A limit counts pairs, not browser paths.
    (tmp_path / "src").mkdir()
    (tmp_path / "src/Page.vue").touch()
    project = tmp_path / "project.json"
    write_json(project, dict(root=".", base=base, pages={route: "src/Page.vue"}, settle=300))
    write_json(tmp_path / "1-inventory/inventory.json", dict(units=[]))
    subprocess.run([sys.executable, "main.py", "run", "--config", project, "--out", tmp_path,
                    "--from", "depth", "--skip-llm", "--depth-limit", "1", "--profile-render"],
                   cwd=skill_root, check=True)
    depth = load_json(tmp_path / "summary.json")["depth"]
    assert depth["mode"] == "transitions" and depth["replays"] == 2
    assert depth["evidence"] == dict(selected=1, completed=1, reviewable=1)
    assert depth["budgetSkipped"] == len(results["pairs"]) - 1 and not depth["timeSkipped"]
    assert (tmp_path / depth["folder"] / "render/timing.json").is_file()
    assert not writes and not (tmp_path / "functional").exists()


def test_transition_guard_needs_persistent_visible_block(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route = "/protection.html"
    monkeypatch.setitem(PAGES, route, """
    <button id="lock" onclick="this.disabled=true;fetch('/api/submit',{method:'POST'})">save</button>
    <button id="brief" onclick="this.disabled=true;setTimeout(()=>this.disabled=false,850);
      fetch('/api/submit',{method:'POST'})">retry</button>
    <script>fetch('/api/items')</script>""")

    def trial(selector):
        steps = [dict(function="e", outcome="click", checks=[],
                      respond=[dict(endpoint="POST /api/submit",pending=True)]) for _ in range(2)]
        button = "#" + selector + ':not([disabled]):not(.is-disabled):not([aria-disabled="true"])'
        return dict(source="transition", id=selector, scenario=dict(transition=True,steps=steps),
                    actions=[dict(begin=0),dict(click=button),dict(checkpoint=0),
                             dict(begin=1),dict(click=button,follow=True),dict(checkpoint=1)])

    rows, _ = explore(skill_root, tmp_path, base, route, [trial("lock"), trial("brief")], step_evidence=True)
    assert not writes
    for key in rows:
        assert not rows[key]["actionErrors"]
    locked = rows["transition:lock"]["trace"]
    guard = locked["checkpoints"][1]["guard"]
    assert guard["kind"] == "disabled" and guard["confirmedMs"] >= 600
    assert not any(r["step"] == 1 for r in locked["requests"])
    brief = rows["transition:brief"]["trace"]
    assert "guard" not in brief["checkpoints"][1]
    assert any(r["step"] == 1 for r in brief["requests"])


def test_transition_separates_automatic_retries_from_clicks(skill_root, tmp_path, site, monkeypatch):
    base, writes = site
    route = "/retry-clock.html"
    monkeypatch.setitem(PAGES, route, """
    <button id="read">read</button>
    <script>
    let n=0;
    async function send() {
      const r = await fetch('/api/items?id=1&_t='+Date.now());
      if (!r.ok && ++n < 3) setTimeout(send, 1000);
    }
    read.onclick=send; fetch('/api/items');
    </script>""")
    key = "GET /api/items"
    steps = [dict(function="e", outcome="failure", checks=[], respond=[dict(endpoint=key,status=500)]),
             dict(function="e", outcome="click", checks=[], respond=[])]
    case = dict(source="transition", id="auto", scenario=dict(transition=True,steps=steps),
                actions=[dict(begin=0), dict(click="#read"), dict(checkpoint=0),
                         dict(begin=1), dict(click="#read",follow=True), dict(checkpoint=1)])
    rows, _ = explore(skill_root, tmp_path, base, route, [case], step_evidence=True)
    trace = rows["transition:auto"]["trace"]
    assert not writes and not trace["blocked"]
    events = [r for r in trace["requests"] if r["step"] >= 0]
    assert [r["step"] for r in events] == [0, 0, 0, 1]
    assert [r.get("serialRetry",False) for r in events] == [False, True, True, False]
    assert trace["checkpoints"][0]["retryWindow"]["quietMs"] >= 1600


def test_transition_query_and_reopen_with_identical_final_screens(tmp_path, site, monkeypatch):
    from argparse import Namespace
    from scripts._lib import load_json, write_json
    from scripts.state_sequences import run
    from scripts.transition_probes import STALE, RESIDUE

    base, writes = site
    route = "/variations.html"
    monkeypatch.setitem(PAGES, route, """
        <div><input id="term"><button id="search" onclick="load()">Search</button></div>
        <table><tbody><tr><td id="cell"></td></tr></tbody></table>
        <button id="open" onclick="panel.hidden=false">Edit</button>
        <div role="dialog" id="panel" hidden><input id="draft">
        <button id="cancel" onclick="panel.hidden=true">Cancel</button></div>
        <script>
          async function load(){
            const r = await fetch('/api/items?name='+term.value);
            if (r.ok) cell.textContent=(await r.json()).data[0].name;
          }
          load();
        </script>""")
    write_json(tmp_path / "config.explore.json", dict(base=base, pages=[route], settle=300))
    write_json(tmp_path / "3-checklist/blocks.json", dict(pages={route: dict(buttons=[
        dict(label="Search", apis=["GET /items"], action=dict(click="#search")),
        dict(label="Cancel", inside="u1", action=dict(click="#cancel"))])}))
    write_json(tmp_path / "0-record/report.json", [dict(route=route, stable=True,
               seeds=[dict(key="GET /api/items", status=200, json=True, arrays=["data"])])])
    write_json(tmp_path / "3-checklist/clicks.json", {route: [dict(id="edit", actions=[dict(click="#open")])]})
    url = base + route
    write_json(tmp_path / "5-render/clicks/report.json", [dict(route=route, url=url, finalUrl=url, stable=True,
               states=[dict(id="dialog", finalUrl=url)],
               candidates=[dict(id="click:edit", outcome="new:dialog", units=["u1"])])])
    out = tmp_path / "out"
    run(Namespace(from_run=tmp_path, out=out, limit=0, jobs=4, stage="run", node_modules=None))
    results = load_json(out / "results.json")
    assert results["replays"] == 5  # two query comparisons share a control
    assert results["counts"] == {"candidate": 2, "observed": 1}
    assert {g["reason"] for g in results["reviewGroups"]} == {STALE, RESIDUE}
    assert not writes


def test_transition_releases_failure_after_dismissal(tmp_path, site, monkeypatch):
    from argparse import Namespace
    from scripts._lib import load_json, write_json
    from scripts.state_sequences import run
    from scripts.transition_probes import REOPENED

    base, writes = site
    route = "/dismiss.html"
    monkeypatch.setitem(PAGES, route, """
      <button id="open" onclick="panel.hidden=false">Edit</button>
      <div id="panel" role="dialog" hidden><input value="draft">
      <button id="save" onclick="saveDraft()">Save</button>
      <button id="cancel" onclick="panel.hidden=true">Cancel</button></div>
      <script>
        fetch('/api/items');
        async function saveDraft() {
          const response=await fetch('/api/submit',{method:'POST',body:'draft'});
          panel.hidden=response.ok;
        }
      </script>""")
    url = base + route
    write_json(tmp_path / "config.explore.json", dict(base=base, pages=[route], settle=300))
    write_json(tmp_path / "3-checklist/blocks.json", dict(pages={route: dict(buttons=[
        dict(label="Cancel", inside="u1", action=dict(click="#cancel"))])}))
    write_json(tmp_path / "3-checklist/clicks.json", {route: [
        dict(id="open", actions=[dict(click="#open")]),
        dict(id="save", actions=[dict(click="#open"), dict(click="#save")])]})
    api = "POST /api/submit"
    write_json(tmp_path / "5-render/clicks/report.json", [dict(
        route=route, url=url, finalUrl=url, stable=True, states=[dict(id="dialog", finalUrl=url)],
        candidates=[dict(id="click:open", outcome="new:dialog", units=["u1"]),
                    dict(id="click:save", outcome="same-as-baseline",
                         commitEvidence=dict(fields=1, success=True, mockedWrites=[api])),
                    dict(id="failure", controlId="click:save", followup=dict(step=2, applied=True,
                                                                          recorded=False, key=api))])])
    out = tmp_path / "out"
    proposal = dict(path=["e1","e2","x1","e1"], trigger=2, endpoint=api, mode="late",
                    expect="draft", hypothesis="old save closes new dialog")
    write_json(tmp_path / "answer.json", [proposal, proposal])
    run(Namespace(from_run=tmp_path, out=out, limit=0, jobs=4, stage="run", node_modules=None,
                  llm_cmd=f"cat '{tmp_path / 'answer.json'}'", llm_paths=5))
    results = load_json(out / "results.json")
    pair, = [p for p in results["pairs"] if p["relation"] == "interrupt"]
    assert pair["status"] == "candidate" and pair["reason"] == REOPENED
    from scripts.transition_probes import DRAFT_CLOSED
    assert results["planner"]["counts"] == {"candidate": 1}
    assert results["planner"]["rejected"] == [dict(index=2, reason="duplicate")]
    assert results["pairs"][-1]["reason"] == DRAFT_CLOSED
    assert (out / "llm/render/dismiss_html/c02-step-7.png").is_file()
    assert not writes
