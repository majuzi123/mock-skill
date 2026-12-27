"""功能图、状态路径、回放和证据汇总。浏览器集成样例见 FUNCTIONS.md。"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.function_pipeline import compile_plan, plan_rules, summarize, validate

ROOT = Path(__file__).resolve().parents[1]


def node(source, *args):
    env = os.environ.copy()
    env.setdefault("NODE_PATH", str(ROOT.parent / "demo-app/preview/tmp/node_modules"))
    p = subprocess.run(["node", "-e", source, *args], cwd=ROOT, text=True, capture_output=True, env=env)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.fixture
def graph():
    return {
        "functions": [{"id": "a", "route": "/p", "op": "publish", "label": "发布", "api": "PUT /items/{}/publish",
                       "effects": {"published": True}},
                      {"id": "b", "route": "/p", "op": "edit", "label": "编辑"}],
        "edges": [{"from": "a", "to": "b", "type": "disables"}],
    }


def test_rules_use_negative_observation_instead_of_click(graph):
    plans = plan_rules(graph)
    validate(plans, graph)
    assert plans[0]["steps"][-1]["outcome"] == "hidden"
    assert plans[1]["steps"] == [{"function": "a", "outcome": "failure"}, {"function": "a", "outcome": "success"}]
    bindings = {x: {"entry": "e", "buttons": {"e": {"action": {"click": x}}}} for x in ["a", "b"]}
    model = {"/p": {"list": "GET /items", "items": "data", "responses": {"success": {"status": 200}},
                    "operations": {"publish": {"successChecks": [{"message": "完成"}]}}}}
    c = compile_plan(plans[0], {f["id"]: f for f in graph["functions"]}, bindings, model)
    assert [a["click"] for a in c["actions"] if "click" in a] == ["a"]
    assert c["scenario"]["steps"][-1]["checks"][-1] == {"selector": "b", "visible": False}


def test_invalid_plans_and_missing_contract(graph):
    p = plan_rules(graph)[0]
    with pytest.raises(ValueError, match="duplicate"):
        validate([p, p], graph)
    with pytest.raises(ValueError, match="missing action contract"):
        compile_plan(p, {f["id"]: f for f in graph["functions"]}, {"a": {}}, {})
    p["steps"][0]["function"] = "unknown"
    with pytest.raises(ValueError, match="unknown function"):
        validate([p], graph)


def test_runtime_object_binding_sequence_and_isolation():
    r = node("""
      const { replay } = require('./tools/function-runtime');
      (async () => {
        const seeds = new Map([['GET /api/items', { json: { rows: [{id:42, active:false}, {id:1}] } }]]);
        const scenario = { fixture:{list:'GET /items', items:'rows'}, steps:[{respond:[
          {endpoint:'PUT /items/{}',required:true,sequence:[
            {status:500, effects:{active:true}}, {status:200,effects:{active:true}}, {pending:true}
          ]}]}]};
        const rt = replay(scenario,seeds);
        const active = () => rt.answer('GET /api/items').body.rows[0].active;
        await rt.begin({evaluate:async()=>{}},0);
        const a = rt.answer('PUT /api/items/42');
        const before = active();
        rt.answer('PUT /api/items/42');
        const after = active();
        const pending = rt.answer('PUT /api/items/42');
        rt.answer('PUT /api/items/42');
        rt.answer('PUT /api/items/1');
        rt.answer('DELETE /api/items/42');
        console.log(JSON.stringify({before,after,pending,trace:rt.trace(),original:seeds.get('GET /api/items').json.rows}));
      })();
    """)
    assert not r["before"] and r["after"] and r["pending"]["pending"]
    assert len(r["trace"]["blocked"]) == 3 and not r["trace"]["unused"]
    assert len(r["original"]) == 2 and not r["original"][0]["active"]


def test_same_screen_can_have_different_verdicts(graph, tmp_path):
    cases = [{"id": str(i), "why": "检查", "scenario": {"steps": [{}, {}]}} for i in range(4)]
    results = []
    for i in range(4):
        points = [{"function": "a", "outcome": "success", "checks": [{"ok": True}]},
                  {"function": "b", "outcome": "hidden", "checks": [{"ok": i != 1}]}]
        results.append({"id": "function:" + str(i), "outcome": "same-as-baseline",
                        "trace": {"checkpoints": points, "blocked": ["unexpected"] if i == 2 else [],
                                  "unused": ["not hit"] if i == 3 else []}})
    summarize(graph, {"/p": cases}, [{"route": "/p", "candidates": results}], [], tmp_path)
    d = json.loads((tmp_path / "results.json").read_text())
    assert [r["status"] for r in d["results"]] == ["pass", "candidate", "inconclusive", "inconclusive"]
    assert d["relationsTested"] == graph["edges"]
    assert d["functions"] == ["a"]


def test_source_only_cli(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    page = src / "Page.vue"
    page.write_text("""<template>
  <div>
    <button v-hasPerm="['sys:item:publish']" v-if="row.status !== PUBLISHED" @click="publish">发布</button>
    <button v-hasPerm="['sys:item:revoke']" v-if="row.status === PUBLISHED" @click="revoke">撤回</button>
    <button v-hasPerm="['sys:item:update']" v-if="row.status !== PUBLISHED" @click="edit">编辑</button>
  </div>
</template>
<script setup>
const row = {status:0}
const PUBLISHED = 1
function publish() { row.status = 1 }
function revoke() { row.status = 0 }
function edit() {}
</script>""")
    original = page.read_bytes()
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"root": ".", "base": "http://localhost:9", "pages": {"/p": "src/Page.vue"}}))
    env = os.environ.copy()
    env.setdefault("NODE_PATH", str(ROOT.parent / "demo-app/preview/tmp/node_modules"))
    if subprocess.run(["node", "-e", "require.resolve('@vue/compiler-sfc')"], env=env, cwd=ROOT).returncode:
        pytest.skip("Vue parser unavailable")
    out = tmp_path / "run"
    res = subprocess.run([sys.executable, "main.py", "functions", "--config", str(cfg), "--out", str(out)],
                         text=True, capture_output=True, cwd=ROOT, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    graph = json.loads((out / "functional/functions.json").read_text())
    assert set(n["op"] for n in graph["functions"]) == {"publish", "revoke", "update"}
    assert any(e["type"] == "disables" and e["to"] == "/p#update" for e in graph["edges"])
    assert any(p["kind"] == "cycle" for p in json.loads((out / "functional/hypotheses.json").read_text()))
    assert page.read_bytes() == original


def test_llm_handoffs_separate_planning_from_grounding(tmp_path):
    from scripts.function_pipeline import run

    class FakePipeline:
        def node(self, step, name, opts):
            dest = self.out / "functional"
            graph = {"functions": [{"id": "A", "route": "/", "op": "create"}, {"id": "B", "route": "/", "op": "query"},
                                   {"id": "C", "route": "/", "op": "other"}], "edges": []}
            (dest / "functions.json").write_text(json.dumps(graph))
            (dest / "bindings.json").write_text(json.dumps({f: {"entry": "b", "buttons": {"b": {"action": {"click": f}}}}
                                                           for f in "ABC"}))

        def llm(self, name, prompt, done, what):
            if done():
                return
            payload = json.loads(prompt.with_suffix(".json").read_text())
            if name == "functional-plan":
                assert len(payload["graph"]["functions"]) == 3 and "bindings" not in payload
                reply = [{"id": "llm-1", "hypothesis": "创建后列表更新",
                          "steps": [{"function": i, "outcome": "success"} for i in "AB"]}]
            else:
                assert set(payload["bindings"]) == {"A", "B"}
                reply = {"llm-1": [{"actions": ["entry"], "checks": [{"message": "成功"}]},
                                   {"actions": ["entry"], "checks": [{"selector": "tr", "visible": True}]}]}
            Path(what).write_text(json.dumps(reply))

    from types import SimpleNamespace
    pipe = FakePipeline()
    pipe.root = pipe.out = tmp_path
    pipe.pages = {"/": "src/page.vue"}
    pipe.args = SimpleNamespace(limit=2, jobs=1, route=None, model=None, from_run=tmp_path, plans=None, stage="plan", strategy="llm")
    assert run(pipe) == 0
    assert run(pipe) == 0
    c = json.loads((tmp_path / "functional/candidates.json").read_text())["/"][0]
    assert [act["click"] for act in c["actions"] if "click" in act] == ["A", "B"]


def test_model_effect_can_enable_or_disable_a_guard():
    data = node("""
      const {predicate, dependencies} = require('./tools/function-graph');
      const nodes = [{id:'a', entity:'task', route:'/', op:'approve', writes:[], effects:{stage:2}, predicates:[]},
                     {id:'b', entity:'task', route:'/', op:'ship', writes:[], effects:{},
                      predicates:[predicate('row.stage === APPROVED','const APPROVED = 2;')]}];
      const b = {a:{overlays:[]},b:{overlays:[]}};
      const one = dependencies(nodes,b,{});
      nodes[0].effects.stage = 3;
      console.log(JSON.stringify([one, dependencies(nodes,b,{})]));
    """)
    assert [x[0]["type"] for x in data] == ["enables", "disables"]


def test_consistency_plan_reuses_an_enabling_cycle(graph):
    graph["functions"] += [{"id": "q", "route": "/p", "label": "查询", "op": "query"},
                           {"id": "v", "route": "/p", "label": "预览", "op": "preview"}]
    graph["edges"] = [{"from": "a", "to": "b", "type": "enables"},
                      {"from": "b", "to": "a", "type": "enables"},
                      {"from": "a", "to": "q", "type": "affects"}]
    p = next(p for p in plan_rules(graph) if p["kind"] == "consistency")
    assert [s["function"] for s in p["steps"]] == ["a", "b", "b", "a", "q", "v"]
    assert p["steps"][1]["outcome"] == "failure"


def test_ground_flag_preserves_custom_failure_site(graph):
    plan = dict(plan_rules(graph)[0], ground=True)
    nodes = {f["id"]: f for f in graph["functions"]}
    bindings = {k: {"entry": "e", "buttons": {"e": {"action": {"click": k}}}} for k in nodes}
    with pytest.raises(ValueError, match="custom grounding"):
        compile_plan(plan, nodes, bindings, {})
    with pytest.raises(ValueError, match="boolean"):
        validate([dict(plan, ground="false")], graph)
    api = nodes["a"]["api"]
    overrides = [dict(actions=["entry"], respond=[{"endpoint": api}],
                      checks=[{"request": api, "count": 0}, {"message": "成功", "present": False}]),
                 dict(checks=[{"selector": "button", "visible": False}])]
    candidate = compile_plan(plan, nodes, bindings, {}, overrides)
    assert candidate["scenario"]["steps"][0]["checks"][1]["present"] is False
    overrides[0]["checks"][1]["present"] = "false"
    with pytest.raises(ValueError, match="present"):
        compile_plan(plan, nodes, bindings, {}, overrides)


def test_runtime_forbidden_message():
    result = node("""
    const {replay} = require('./tools/function-runtime');
    (async () => {
      const rt = replay({steps:[{respond:[], checks:[{message:'新增成功',present:false}]}]},new Map());
      global.window = {__functionMessages: [{step:0,text:'新增成功'}]};
      const page = {evaluate: (fn,x) => fn(x), screenshot: async () => {}};
      await rt.checkpoint(page,0,'.','c01');
      window.__functionMessages = [{step:1,text:'新增成功'}];
      await rt.checkpoint(page,0,'.','c02');
      console.log(JSON.stringify(rt.trace().checkpoints.map(p => p.checks[0].ok)));
    })();
    """)
    assert result == [False, True]


def test_build_graph_from_root_without_business_inputs(tmp_path):
    folder = tmp_path / 'src/views/orders'
    folder.mkdir(parents=True)
    page = folder / 'index.vue'
    page.write_text("""<template>
  <button v-hasPerm="['shop:order:approve']" @click="approve(row)">审核</button>
  <button v-hasPerm="['shop:order:ship']" :disabled="row.stage !== READY" @click="ship(row)">发货</button>
  <button v-hasPerm="['shop:order:archive']" v-if="row.stage === 0" @click="archive(row)">归档</button>
</template>
<script setup>
const READY = 2
const row = {stage:0}
function approve(row) { row.stage = READY }
function ship(row) {}
function archive(row) { if (row.active) row.stage = 2 }
</script>""")
    original = page.read_bytes()
    (folder / 'components').mkdir()
    (folder / 'components/Field.vue').write_text('<template><div>Inner</div></template>')
    env = os.environ.copy()
    env.setdefault("NODE_PATH", str(ROOT.parent / "demo-app/preview/tmp/node_modules"))
    out = tmp_path / 'out'
    subprocess.run([sys.executable, "main.py", "functions", "--root", tmp_path, "--out", out, "--stage", "graph"],
                   cwd=ROOT, env=env, check=True)
    inputs = json.loads((out / "functional/input.json").read_text())
    assert inputs["pages"] == {"/orders": "src/views/orders/index.vue"}
    assert not {"models", "base", "login"} & inputs.keys()
    g = json.loads((out / "functional/functions.json").read_text())
    by_op = {n["op"]: n for n in g["functions"]}
    assert by_op["approve"]["effects"] == {"stage": 2}
    assert not by_op["archive"]["effects"]
    assert {(e["to"], e["type"]) for e in g["edges"] if e["from"] == "/orders#approve"} == {
        ("/orders#ship", "enables"), ("/orders#archive", "disables")}
    assert page.read_bytes() == original


def test_inferred_fixtures_use_recorded_shape_and_preserve_seed():
    data = node("""
    const {replay} = require('./tools/function-runtime');
    const original = {code:'ok', result:{rows:[{id:'17', title:'Hello'},{id:'18'}],total:2}};
    const seeds = new Map([['GET /proxy/orders',{json:original}]]);
    const rt = replay({fixture:{inferred:true,list:'GET /orders',items:'rows',total:'total'},
      steps:[{respond:[{endpoint:'GET /orders/{}/form',payload:'row'},
                       {endpoint:'GET /departments/options',payload:'empty-list'},
                       {endpoint:'PUT /orders/{}/approve',payload:'empty',effects:{stage:2}}]}]},seeds);
    (async () => {
      await rt.begin({evaluate:async()=>{}},0);
      const body = req => rt.answer(req).body;
      console.log(JSON.stringify([body('GET /departments/options'),body('GET /orders/17/form'),
        body('PUT /orders/17/approve'),body('GET /orders'),original]));
    })();
    """)
    options, form, reply, after, original = data
    assert options == {"code": "ok", "result": []}
    assert form["result"] == {"id": "17", "title": "Hello"}
    assert reply == {"code": "ok", "result": None}
    assert after["result"]["total"] == 1 and after["result"]["rows"][0]["stage"] == 2
    assert len(original["result"]["rows"]) == 2 and "stage" not in original["result"]["rows"][0]


def test_inferred_row_obeys_imported_guard_and_never_falls_back_to_forbidden_row(tmp_path):
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "constants.ts").write_text('export const LOCKED = "LOCKED";')
    (folder / "List.vue").write_text("""<script setup lang="ts">
import { LOCKED } from './constants'
</script>""")
    data = node("""
      const {analyseValues} = require('./tools/function-effects');
      const {predicate} = require('./tools/function-graph');
      const {replay} = require('./tools/function-runtime');
      const constants = analyseValues(process.argv[1])('src/List.vue').constants;
      const guard = predicate('row.code !== LOCKED', constants);
      const fixture = {inferred:true, list:'GET /roles', items:'list', guards:[guard],
                       idLists:['GET /roles/{}/menu-ids']};
      const start = list => replay({fixture,steps:[]}, new Map([['GET /roles',{json:{code:200,data:{list}}}]]));
      const locked = {id:'1', code:'LOCKED'};
      const rt = start([locked,{id:'2',code:'EDITOR'}]);
      let error = '';
      try { start([locked]); } catch(e) { error = e.message; }
      console.log(JSON.stringify([rt.trace().objectId,rt.answer('GET /roles/2/menu-ids').body,
        rt.answer('GET /roles/1/menu-ids').abort,error]));
    """, str(tmp_path))
    assert data[:3] == ['2', {"code": 200, "data": []}, True]
    assert 'entry guards' in data[3]


def test_source_derived_actions_and_no_unverified_success():
    from scripts.function_pipeline import infer_fixtures

    nodes = {
        k: dict(id=k, route="/orders", op=k, entity="order", effects={}, apis=[], predicates=[])
        for k in ("create", "update")
    }
    nodes["update"]["apis"] = ["GET /orders/{}/form"]
    nodes["update"]["predicates"] = [dict(field="code", path="row.code", equals=False, value="SYSTEM")]
    graph = {"functions": list(nodes.values()), "collections": {"/orders": dict(endpoint="GET /orders", items="rows")}}
    bindings = {k: dict(entry="b", cancel="c", inputs=[dict(selector="input[name=title]")],
                        buttons={"b": {"action": {"click": k}}, "c": {"action": {"click": "cancel"}}}) for k in nodes}
    fixtures = infer_fixtures(graph, bindings)
    plan = dict(id="reset", hypothesis="shared form", steps=[
        dict(function="create", outcome="cancel"), dict(function="update", outcome="open")])
    c = compile_plan(plan, nodes, bindings, fixtures)
    assert c["scenario"]["fixture"]["guards"] == nodes["update"]["predicates"]
    assert c["scenario"]["steps"][1]["respond"][0]["payload"] == "row"
    assert c["actions"][2]["fill"][1] == c["scenario"]["steps"][1]["checks"][1]["notValue"]
    plan["steps"][0]["outcome"] = "success"
    nodes["create"]["api"] = "POST /orders"
    with pytest.raises(ValueError, match="missing UI oracle"):
        compile_plan(plan, nodes, bindings, fixtures)


@pytest.mark.parametrize("waits", [False, True])
def test_edit_read_race_and_ordered_control(waits):
    from scripts.function_pipeline import infer_fixtures
    api = "GET /orders/{}/form"
    nodes = {op: dict(id=op, label=op, route="/p", op=op, entity="order", effects={}, apis=[])
             for op in ("create", "update")}
    nodes["update"]["apis"] = [api]
    graph = dict(functions=list(nodes.values()), edges=[{"from": "update", "to": "create", "type": "shares"}],
                 collections={"/p": dict(endpoint="GET /orders", items="rows")})
    bindings = {op: dict(entry="b", cancel="c", inputs=[dict(field="name", selector="#name")],
                         edges=[dict(button="b", block="form", needs=[api + " succeeds"] if waits else [])],
                         overlays=["form"], buttons={"b": {"action": {"click": op}}, "c": {"action": {"click": "cancel"}}})
                for op in nodes}
    fixtures = infer_fixtures(graph, bindings)
    ordered, late = plan_rules(graph)[-2:]
    delayed = compile_plan(late, nodes, bindings, fixtures)
    control = compile_plan(ordered, nodes, bindings, fixtures)
    assert {"release": "edit-form"} in delayed["actions"]
    assert ({"click": "cancel"} in delayed["actions"]) == (not waits)
    assert {"click": "cancel"} in control["actions"]
    assert "hold" not in control["scenario"]["steps"][0]["respond"][0]
    assert delayed["scenario"]["steps"][0]["respond"][0]["required"]
    assert delayed["scenario"]["steps"][2]["checks"] == control["scenario"]["steps"][2]["checks"]


def test_read_release_validation(graph):
    nodes = {f["id"]: f for f in graph["functions"]}
    plan = dict(id="case", steps=[dict(function=k, outcome="open") for k in nodes], hypothesis="read")
    binding = dict.fromkeys(nodes, {})
    check = [{"selector": "input", "visible": True}]
    read = dict(endpoint="GET /page", hold="old")
    steps = [dict(respond=[read], checks=check), dict(checks=check)]
    with pytest.raises(ValueError, match="unreleased"):
        compile_plan(plan, nodes, binding, {}, steps)
    steps[1]["actions"] = [dict(release="wrong")]
    with pytest.raises(ValueError, match="previously held"):
        compile_plan(plan, nodes, binding, {}, steps)
    for wrong in [dict(endpoint="PUT /page"), dict(delay=2), dict(pending=True), dict(sequence=[{}])]:
        steps[0]["respond"] = [{**read, **wrong}]
        with pytest.raises(ValueError, match="single read"):
            compile_plan(plan, nodes, binding, {}, steps)


def test_release_delivers_once_and_preserves_request_origin():
    result = node("""
      const {replay} = require('./tools/function-runtime');
      const rt = replay({steps:[{respond:[{endpoint:'GET /form',hold:'old',required:true}]},{respond:[]}]},new Map());
      (async () => {
        const page = {evaluate:async()=>{}};
        let deliveries=0;
        await rt.begin(page,0);
        const reply=rt.answer('GET /form');
        rt.hold(reply.hold,async()=>{deliveries++});
        const status=rt.trace().requests[0].status, unused=rt.trace().unused;
        await rt.begin(page,1);
        await rt.release('old');
        let caught=false;
        try {await rt.release('old')} catch {caught=true}
        console.log(JSON.stringify({deliveries,caught,status,unused,trace:rt.trace()}));
      })();
    """)
    assert result["status"] == "held" and result["unused"] == [{"hold": "old"}]
    assert result["caught"] and result["deliveries"] == 1 and result["trace"]["unused"] == []
    request, = result["trace"]["requests"]
    assert (request["step"], request["deliveredAtStep"], request["status"]) == (0, 1, 200)


def test_step_graph_retains_self_loops_and_excludes_incomplete_paths():
    from scripts.function_pipeline import step_graph
    def row(route, status):
        return dict(id="case", route=route, status=status, trace={"checkpoints": [
            dict(hash="same", function="f", outcome="pending", checks=[dict(ok=ok)]) for ok in [True, False]]})
    g = step_graph([row("/a", "candidate"), row("/b", "candidate"), row("/c", "inconclusive")])
    assert len(g["nodes"]) == len(g["edges"]) == 2
    assert all(e["from"] == e["to"] and not e["passed"] for e in g["edges"])
    assert [v["passed"] for v in g["nodes"][0]["visits"]] == [True, False]


def test_inferred_retry_has_negative_feedback_and_refresh_check(graph):
    from scripts.function_pipeline import infer_fixtures
    graph["collections"] = {"/p": dict(endpoint="GET /items", items="rows", variable="items")}
    graph["edges"][0]["type"] = "enables"
    a, b = graph["functions"]
    a.update(entity="item", writes=["items"])
    b.update(entity="item")
    bindings = {k: dict(entry="e", buttons={"e": {"action": {"click": k}}}) for k in ["a", "b"]}
    bindings["a"]["messages"] = {"ok": "发布成功"}
    fixture = infer_fixtures(graph, bindings)
    retry = next(p for p in plan_rules(graph) if p["kind"] == "retry")
    result = compile_plan(retry, {"a": a, "b": b}, bindings, fixture)
    failed, retried = result["scenario"]["steps"]
    assert failed["respond"][0]["status"] == 500 and "effects" not in failed["respond"][0]
    assert {"message": "发布成功", "present": False} in failed["checks"]
    assert {"request": "GET /items"} in retried["checks"]
    assert fixture["/p"]["operations"]["publish"]["afterRefresh"] == [{"selector": "b", "visible": True}]


def test_inverse_transitions_keep_click_controls_and_require_real_setup(graph, tmp_path):
    from scripts.depth_budget import select
    from scripts.function_pipeline import infer_fixtures
    graph["collections"] = {"/p": dict(endpoint="GET /items", items="rows", variable="items")}
    graph["edges"] = [{"from": a, "to": b, "type": "enables"} for a, b in (("a", "b"), ("b", "a"))]
    nodes = {n["id"]: n for n in graph["functions"]}
    nodes["b"].update(op="revoke", label="撤回", api="PUT /items/{}/revoke", effects={"published": False})
    for n in nodes.values():
        n.update(entity="item", writes=["items"])
    bindings = {k: dict(entry="e", buttons={"e": {"action": {"click": k}}},
                        messages={"ok": n["label"]+"成功"}) for k, n in nodes.items()}
    models = infer_fixtures(graph, bindings)
    plans = [p for p in plan_rules(graph) if p["kind"] in ("single-submit", "double-submit")]
    cases = [compile_plan(p, nodes, bindings, models) for p in plans]
    chosen, _, _ = select(plans, bindings, {"/p": cases}, 2)
    control, repeat = chosen["/p"]
    assert control["scenario"] == repeat["scenario"]
    assert control["actions"][-2] == {"wait": 600}
    assert repeat["actions"][-2] == {"click": "b", "optional": True}
    assert repeat["scenario"]["steps"][-1]["checks"][0] == {"request": nodes["b"]["api"], "count": 0}
    trace = dict(checkpoints=[dict(checks=[dict(ok=ok)]) for ok in (True, False, False)])
    result = summarize(graph, {"/p": [repeat]}, [dict(route="/p", candidates=[
        dict(id="function:"+repeat["id"], trace=trace)])], [], tmp_path)
    assert result["counts"] == {"inconclusive": 1}


def test_graph_snapshot_rejects_wrong_routes(tmp_path):
    from types import SimpleNamespace
    from scripts.function_pipeline import run
    folder = tmp_path / "snapshot/functional"
    folder.mkdir(parents=True)
    (folder / "input.json").write_text(json.dumps(dict(root=str(tmp_path), pages={"/wrong": "page.vue"})))
    args = SimpleNamespace(limit=2, jobs=1, route=[], from_graph=folder.parent)
    with pytest.raises(ValueError, match="different project or route"):
        run(SimpleNamespace(out=tmp_path, root=tmp_path, pages={"/p": "page.vue"}, args=args))


def edit_graph():
    """An edit form that saves through its own request, next to a create form on the same page."""
    nodes = {k: dict(id=k, route="/orders", op=k, entity="order", label=k, effects={}, apis=[], predicates=[])
             for k in ("create", "update")}
    nodes["create"].update(api="POST /orders", apis=["POST /orders"])
    nodes["update"].update(api="PUT /orders/{}", apis=["PUT /orders/{}", "GET /orders/{}"])
    graph = {"functions": list(nodes.values()), "edges": [],
             "collections": {"/orders": dict(endpoint="GET /orders", items="rows")}}
    bindings = {k: dict(entry="b", cancel="c", submit="s", submitCloses=True, overlays=["u1"], messages={},
                        inputs=[dict(selector="input[name=title]")],
                        edges=[dict(button="b", block="u1", needs=["GET /orders/{} succeeds"] if k == "update" else [])],
                        buttons={x: {"action": {"click": k + "-" + x}} for x in "bcs"}) for k in nodes}
    return graph, nodes, bindings


def test_edit_form_rules_come_in_controlled_pairs():
    from scripts.function_pipeline import infer_fixtures
    graph, nodes, bindings = edit_graph()
    fixtures = infer_fixtures(graph, bindings)
    plans = {p["kind"]: p for p in plan_rules(graph)}
    assert {"single-submit", "double-submit", "load-ok", "load-failure", "retry"} <= set(plans)
    compiled = {k: compile_plan(plans[k], nodes, bindings, fixtures) for k in plans if k != "retry" or True}
    wait, again = (compiled[k]["scenario"]["steps"] for k in ("single-submit", "double-submit"))
    # both hold the same save request and expect no second write; only the second action differs
    assert wait == again and wait[0]["respond"][-1] == dict(endpoint="PUT /orders/{}", pending=True, required=True)
    assert {"request": "PUT /orders/{}", "count": 0} in again[1]["checks"]
    press = [a for a in compiled["double-submit"]["actions"] if a.get("optional")]
    assert press == [{"click": "update-s", "optional": True}]
    assert {"wait": 600} in compiled["single-submit"]["actions"]
    ok, failed = (compiled[k]["scenario"]["steps"] for k in ("load-ok", "load-failure"))
    assert failed[0]["respond"][-1]["status"] == 500 and failed[0]["checks"] == [{"request": "GET /orders/{}", "status": 500}]
    assert {"request": "POST /orders", "count": 0} in failed[1]["checks"] and {"request": "PUT /orders/{}", "count": 1} in ok[1]["checks"]
    # a retry is judged by what the source names: the form stays after a failure and closes after a success
    retry = compiled["retry"]["scenario"]["steps"]
    assert {"selector": "input[name=title]", "visible": True} in retry[0]["checks"]
    assert {"selector": "input[name=title]", "visible": False} in retry[1]["checks"]


def test_no_success_oracle_without_source_evidence_and_gaps_are_named():
    from scripts.function_pipeline import contract_gaps, infer_fixtures
    graph, nodes, bindings = edit_graph()
    bindings["update"]["submitCloses"] = False
    fixtures = infer_fixtures(graph, bindings)
    retry = next(p for p in plan_rules(graph) if p["kind"] == "retry" and p["steps"][0]["function"] == "update")
    with pytest.raises(ValueError, match="missing UI oracle"):
        compile_plan(retry, nodes, bindings, fixtures)
    bindings["create"].update(inputs=[], unaddressedInputs=[{"field": "form.title"}])
    gaps = contract_gaps(graph, bindings)
    assert gaps["update"] == [] and "既无 placeholder 也无表单项标签" in gaps["create"][0]
    plan = dict(id="x", hypothesis="h", steps=[dict(function="create", outcome="cancel"), dict(function="update", outcome="open")])
    with pytest.raises(ValueError, match="缺 可定位的文本输入框"):
        compile_plan(plan, nodes, bindings, infer_fixtures(graph, bindings), gaps=gaps)
    bindings["update"].pop("cancel")
    plan["steps"] = plan["steps"][::-1]
    plan["steps"][0]["outcome"], plan["steps"][1]["outcome"] = "cancel", "open"
    with pytest.raises(ValueError, match="missing action contract"):
        compile_plan(plan, nodes, bindings, infer_fixtures(graph, bindings), gaps=contract_gaps(graph, bindings))


def test_failed_control_makes_the_pair_inconclusive(graph, tmp_path):
    cases = [{"id": k, "why": k, "scenario": {"steps": [{}]}} for k in ("control", "variant")]
    point = lambda ok: {"checkpoints": [{"function": "a", "outcome": "open", "hash": "h", "checks": [{"ok": ok}]}]}
    results = [{"id": "function:control", "trace": point(False)}, {"id": "function:variant", "trace": point(False)}]
    summarize(graph, {"/p": cases}, [{"route": "/p", "candidates": results}], [], tmp_path, {"variant": "control"})
    rows = json.loads((tmp_path / "results.json").read_text())["results"]
    assert [r["status"] for r in rows] == ["inconclusive", "inconclusive"] and "对照组" in rows[1]["note"]


def test_inputs_are_found_by_form_item_label_and_shared_save(tmp_path):
    out = node("""
      const { parse } = require('@vue/compiler-sfc');
      const src = `<template><el-dialog><el-form>
        <el-form-item label="Title"><el-input v-model="temp.title" /></el-form-item>
        <el-form-item label="Name"><el-input v-model="temp.name" placeholder="Your name" /></el-form-item>
        <el-form-item><el-input v-model="temp.note" /></el-form-item>
        <el-form-item label="Pwd"><el-input v-model="temp.pwd" type="password" /></el-form-item>
      </el-form></el-dialog><el-form-item label="Title"><el-input v-model="query.title" /></el-form-item></template>`;
      const fs = require('fs'); const file = process.argv[1] + '/a.vue'; fs.writeFileSync(file, src);
      const m = require('./tools/function-graph.js');
      console.log(JSON.stringify(m.templateInfo(src)));
    """, str(tmp_path))
    assert [(i["field"], i["by"]) for i in out["inputs"]] == [("temp.title", "label"), ("temp.name", "placeholder")]
    assert '@role="dialog"' in out["inputs"][0]["selector"] and 'normalize-space()="Title"' in out["inputs"][0]["selector"]
    assert [i["field"] for i in out["unaddressed"]] == ["temp.note"]


def test_forms_and_lists_are_read_from_a_breadth_run(tmp_path):
    """What the source does not show is taken from the states the breadth run saved, never guessed."""
    clicks = tmp_path / "5-render/clicks/system_user"
    ends = tmp_path / "5-render/endpoints/system_user"
    clicks.mkdir(parents=True)
    ends.mkdir(parents=True)
    (clicks / "c01.html").write_text("<html></html>")
    (clicks / "report.json").write_text(json.dumps({"candidates": [
        {"id": 'click:click "搜索" src/a.vue:3', "kind": "click", "outcome": "new:c02"},
        {"id": 'click:click "编辑" > "确定" src/a.vue:8', "kind": "click", "outcome": "new:c03"},
        {"id": 'click:click "新增" src/a.vue:8', "kind": "click", "outcome": "new:c01"}]}))
    (ends / "baseline.html").write_text("<table><td>Ann Lee</td><td>ann@x.io</td><td>华东分部</td></table>")
    (ends / "seeds.json").write_text(json.dumps({
        "GET /api/users": {"body": {"code": 0, "result": {"items": [{"id": 7, "name": "Ann Lee", "mail": "ann@x.io"}], "total": 1}}},
        "GET /api/depts": {"body": {"code": 0, "result": [{"id": 1, "name": "华东分部"}]}},
        "PUT /api/users/7": {"body": {"result": [{"id": 7, "name": "Ann Lee", "mail": "ann@x.io"}]}}}))
    out = node("""
      const m = require('./tools/function-observe.js');
      const found = { inputs: [{ label: '用户名', placeholder: '请输入' }, { label: '昵称', placeholder: '请输入' }, { label: '', placeholder: '备注' }, { label: '', placeholder: '' }],
                      buttons: [{ text: '', aria: 'Close this dialog' }, { text: '保 存', aria: '' }] };
      console.log(JSON.stringify({ form: m.form(found), state: m.stateOf(process.argv[1], '/system/user', [{ file: 'src/a.vue', line: 8 }]),
                                   list: m.collectionOf(process.argv[1], '/system/user'), none: m.collectionOf(process.argv[1], '/other') }));
    """, str(tmp_path))
    assert [i["field"] for i in out["form"]["inputs"]] == ["用户名", "昵称", "备注"]      # a shared placeholder names no input
    assert out["form"]["cancel"]["action"]["click"].endswith('button[@aria-label="Close this dialog"]')
    assert out["form"]["submit"]["label"] == "保 存"
    assert out["state"].endswith("clicks/system_user/c01.html")                           # one click on this entry, not a path through it
    assert (out["list"]["endpoint"], out["list"]["items"], out["list"]["total"], out["list"]["via"]) == ("GET /api/users", "result.items", "result.total", "observed")
    assert out["none"] is None


def test_unfinished_read_never_allows_writes_or_ambiguous_endpoints():
    from scripts.function_pipeline import infer_fixtures
    graph, nodes, bindings = edit_graph()
    model = infer_fixtures(graph, bindings)
    plans = {p["kind"]: p for p in plan_rules(graph)}
    case = compile_plan(plans["load-pending"], nodes, bindings, model)
    read, submit = case["scenario"]["steps"]
    assert read["respond"][-1] == dict(endpoint="GET /orders/{}", pending=True, required=True)
    assert read["checks"] == [dict(request="GET /orders/{}", status="pending")]
    assert submit["checks"] == [dict(request="POST /orders", count=0), dict(request="PUT /orders/{}", count=0)]
    assert next(a["editSubmit"] for a in case["actions"] if "editSubmit" in a)["allowClosed"]
    nodes["update"]["api"] = nodes["create"]["api"]
    with pytest.raises(ValueError, match="cannot distinguish"):
        compile_plan(plans["load-pending"], nodes, bindings, model)


def test_read_variants_share_one_review_group_but_validation_is_not_a_pass(graph, tmp_path):
    keys = ["control", "error", "pending", "different", "invalid"]
    cases = [dict(id=k, why=k, scenario={"steps": [{}]}) for k in keys]
    reports = []
    for k in keys:
        check = dict(request="PUT /item" if k == "different" else "POST /item", count=0)
        point = dict(function="a", outcome="open", checks=[dict(check=check, ok=k in ("control", "invalid"))],
                     edit={"validationBlocked": k == "invalid"})
        reports.append(dict(id="function:" + k, trace={"checkpoints": [point]}))
    summarize(graph, {"/p": cases}, [dict(route="/p", candidates=reports)], [], tmp_path,
              {k: "control" for k in keys[1:]})
    data = json.loads((tmp_path / "results.json").read_text())
    assert data["counts"] == {"pass": 1, "candidate": 3, "inconclusive": 1}
    assert [g["scenarios"] for g in data["reviewGroups"]] == [["error", "pending"], ["different"]]
    assert "校验" in data["results"][-1]["note"]


def test_semantic_edit_flows_bind_to_real_writes_and_require_distinct_rows():
    from scripts.function_pipeline import infer_fixtures
    graph, nodes, bindings = edit_graph()
    nodes['update']['editField'] = 'form.name'
    bindings['update']['inputs'][0]['field'] = 'form.name'
    fixtures = infer_fixtures(graph, bindings)
    plans = {p['kind']: p for p in plan_rules(graph)}
    target = compile_plan(plans['target-row'], nodes, bindings, fixtures)
    assert target['scenario']['fixture']['targetField'] == 'name'
    assert 'rowEntry' in target['actions'][1]
    case = compile_plan(plans['read-back'], nodes, bindings, fixtures)
    first, write, reopened = case['scenario']['steps']
    assert first['checks'][1]['inputRecordField'] == 'name'
    assert write['respond'][0]['copyFields'] == ['name']
    assert write['checks'][0]['bodyFields']['name'] == reopened['checks'][0]['value']
    result = node("""
      const {replay}=require('./tools/function-runtime');
      const scenario=JSON.parse(process.argv[1]);
      const seed=rows=>new Map([['GET /orders',{json:{rows}}]]);
      const rows=[{id:1,name:'first'},{id:2,name:'second'}];
      const rt=replay(scenario,seed(rows));
      (async()=>{
        await rt.begin({evaluate:async()=>{}},1);
        rt.answer('PUT /orders/1');
        const trace=rt.trace();
        let invalid=false;
        try { replay(scenario,seed(rows.slice(0,1))); } catch(e){invalid=/distinguishable/.test(e.message)}
        console.log(JSON.stringify({trace,invalid}));
      })();
    """, json.dumps(target['scenario']))
    assert result['invalid']
    assert result['trace']['objectId'] == 2
    assert result['trace']['requests'][0]['targetMatches'] is False
    assert result['trace']['blocked'] == []


def test_query_order_variants_validate_parameters_and_freeze_held_result():
    from scripts.function_pipeline import infer_fixtures
    graph, nodes, bindings = edit_graph()
    bindings['update']['inputs'][0]['field'] = 'form.name'
    nodes['q'] = dict(id='q', op='query', route='/orders', api='GET /orders', label='search')
    graph['functions'].append(nodes['q'])
    bindings['q'] = dict(entry='go', buttons={'go': {'action': {'click': '#go'}}},
                         search=[dict(key='keyword',selector='#query')])
    models = infer_fixtures(graph, bindings)
    planned = {p['kind']:p for p in plan_rules(graph)}
    control, late = [compile_plan(planned[k], nodes, bindings, models) for k in ['search-ordered','search-late']]
    assert late['actions'][-2] == {'release':'first-search'}
    steps = late['scenario']['steps']
    assert control['scenario']['steps'][-1]['checks'] == steps[-1]['checks']
    assert steps[0]['checks'][0]['queryFields'] == {'keyword':'TrialA731'}
    result = node("""
      const {replay}=require('./tools/function-runtime');
      const rows=[{id:1,name:'first'}];
      const rt=replay(JSON.parse(process.argv[1]),new Map([['GET /orders',{json:{rows}}]]));
      const page={evaluate:async()=>{}};
      (async()=>{
        await rt.begin(page,0);
        const a=rt.answer('GET /orders',null,{keyword:'TrialA731'});
        let data=null;
        rt.hold(a.hold,async()=>{data=a.body.rows[0].name});
        await rt.begin(page,1);
        const b=rt.answer('GET /orders',null,{keyword:'TrialB732'});
        await rt.begin(page,2);await rt.release(a.hold);
        console.log(JSON.stringify([data,b.body.rows[0].name,rows[0].name,rt.trace().requests[0].deliveredAtStep]));
      })()
    """, json.dumps(late['scenario']))
    assert result == ['TrialA731','TrialB732','first',2]
    bindings['q']['search'] *= 2
    with pytest.raises(ValueError,match='unambiguous'):
        compile_plan(planned['search-late'], nodes, bindings, models)


def test_search_binding_excludes_other_dialog_and_automatic_change_handlers():
    got = node("""
        const {templateInfo}=require('./tools/function-graph');
        console.log(JSON.stringify(templateInfo(`<template>
        <el-input placeholder="Keyword" v-model="params.q" />
        <el-input placeholder="auto" v-model="params.auto" @input="load" />
        <el-dialog><el-input v-model="form.name" placeholder="Name"/>
        <DictSelect v-model="form.kind" code="item_kind" /></el-dialog>
        </template>`)));
    """)
    assert [f['key'] for f in got['search']] == ['q']
    assert got['dictionaries'][0]['field'] == 'kind'
    assert got['dictionaries'][0]['code'] == 'item_kind'


def test_wrong_query_setup_is_inconclusive(graph, tmp_path):
    case = dict(id='q', why='test', scenario={'steps':[dict(respond=[dict(payload='search-result')])]})
    trace = {'checkpoints':[dict(function='a', outcome='open',checks=[dict(ok=False)])]}
    summarize(graph, {'/p':[case]}, [dict(route='/p',candidates=[dict(id='function:q',trace=trace)])], [], tmp_path)
    assert json.loads((tmp_path / 'results.json').read_text())['counts'] == {'inconclusive': 1}


def test_dialog_search_must_not_treat_observed_english_labels_as_request_fields():
    from scripts.semantic_paths import input_key
    with pytest.raises(ValueError, match="mapping"):
        input_key(dict(inputs=[dict(by="observed-label", field="Label")]))


def test_single_resource_wins_only_with_unambiguous_collection():
    from scripts.function_pipeline import owner_of
    graph, nodes, bindings = edit_graph()
    nested = dict(nodes['update'], id="detail", api="PUT /orders/{}/items/{}")
    bindings["detail"] = bindings["update"]
    functions = graph["functions"] + [nested]
    assert owner_of("update", functions, bindings) is None
    assert owner_of("update", functions, bindings, graph["collections"]["/orders"]) == "update"
    nested["api"] = "PATCH /orders/{}"
    assert owner_of("update", functions, bindings, graph["collections"]["/orders"]) is None


def test_create_retry_keeps_draft_and_requires_both_mocked_requests():
    from scripts.function_pipeline import infer_fixtures
    graph, nodes, bindings = edit_graph()
    bindings["create"]["inputs"][0]["field"] = "form.title"
    models = infer_fixtures(graph, bindings)
    plan = dict(id="retry", hypothesis="retry", kind="retry",
                steps=[dict(function="create", outcome=o) for o in ("failure", "success")])
    case = compile_plan(plan, nodes, bindings, models)
    assert case["scenario"]["writeRetry"] == "create-retry"
    opened, failed, success = case["scenario"]["steps"]
    assert opened["outcome"] == "open"
    assert [x["respond"][0]["status"] for x in (failed, success)] == [500, 200]
    assert "insertId" not in failed["respond"][0] and success["respond"][0]["insertId"]
    assert failed["checks"][0]["bodyFields"] == success["checks"][0]["bodyFields"] == {"title": "UXnew731"}
    assert case["actions"][-2] == {"click": "create-s"}
    assert len([a for a in case["actions"] if "editSubmit" in a]) == 1
    bindings["create"]["inputs"][0]["by"] = "observed"
    with pytest.raises(ValueError, match="mapping"):
        compile_plan(plan, nodes, bindings, models)


def test_delete_retry_must_confirm_again():
    f = dict(id="del", op="delete", route="/orders", api="DELETE /orders/{}")
    b = dict(entry="b", buttons={"b": {"action": {"click": ".remove"}}},
             edges=[dict(button="b", needs=["confirmation box: OK"])])
    model = dict(inferred=True, list="GET /orders", items="rows", operations={},
                 responses=dict(success=dict(status=200), failure=dict(status=500)))
    plan = dict(id="retry", hypothesis="retry", kind="retry",
                steps=[dict(function="del", outcome=o) for o in ("failure", "success")])
    case = compile_plan(plan, {"del": f}, {"del": b}, {"/orders": model})
    steps = case["scenario"]["steps"]
    assert [x["outcome"] for x in steps] == ["open", "failure", "open", "success"]
    assert steps[0]["checks"][1]["count"] == steps[2]["checks"][1]["count"] == 0
    assert steps[3]["respond"][0]["remove"] and not steps[1]["respond"][0].get("remove")
    b["edges"] = []
    with pytest.raises(ValueError, match="missing action contract"):
        compile_plan(plan, {"del": f}, {"del": b}, {"/orders": model})
