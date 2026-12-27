"""Evidence boundaries for observed queries, controlled timing, and single-page dependencies."""
import json
import subprocess
from pathlib import Path

import pytest

from scripts.function_pipeline import compile_plan, infer_fixtures, plan_rules


def node(source, *args):
    process = subprocess.run(["node", "-e", source, *args], cwd=Path(__file__).parents[1],
                             capture_output=True, text=True, check=True)
    return json.loads(process.stdout)


def test_observed_form_needs_a_unique_submit_and_record_field():
    observed = node("""
    const {formOf,identify} = require('./tools/function-search');
    const form = '<form><input codefield="product"><input data-range="start"><button><span>查 询</span></button></form>';
    const a = formOf(form);
    console.log(JSON.stringify([a,formOf(form+form),identify(a,[], '', ['name']),identify(a,[], '', ['product'])]));
    """)
    assert len(observed[0]["fields"]) == 1
    assert observed[1:3] == [None, None]
    assert observed[3]["key"] == "product" and "codefield" in observed[3]["selector"]


def test_select_exact_grid_schema_from_local_import(tmp_path):
    (tmp_path/"fields.ts").write_text("""
        export function useGridFormSchema() {return [{component:'Input',fieldName:'wrong'}]}
        export function useItemGridFormSchema() {return [{component:'Input',fieldName:'title'},
            {component:'Select',fieldName:'status'}]}
    """)
    found = node("""
      const {schemaKeys,identify}=require('./tools/function-search');
      const source="import {useItemGridFormSchema} from './fields'; const page={schema:useItemGridFormSchema()}";
      const keys=schemaKeys(process.argv[1],'page.vue',source);
      const pick=fields=>identify({label:'Search',fields},keys,source,['title']);
      console.log(JSON.stringify([keys,pick([{}]),pick([{},{}])]));
    """, str(tmp_path))
    assert found[0] == ["title"] and "nth=0" in found[1]["selector"] and found[2] is None


def test_post_search_requires_matched_parameters_and_does_not_require_record_id():
    endpoint = "POST /goods/list"
    query = dict(id="find", op="query", route="/shop", label="Search", api=endpoint, evidence=[])
    graph = dict(functions=[query], edges=[], collections={"/shop": dict(endpoint=endpoint, items="data")})
    binding = dict(entry="go", buttons={"go": dict(action=dict(click="#go"))},
                   search=[dict(key="title", selector="#q")])
    bindings = {"find": binding}
    plans = plan_rules(graph)
    models = infer_fixtures(graph, bindings)
    case = compile_plan(plans[1], {"find": query}, bindings, models)
    scenario = case["scenario"]
    assert scenario["fixture"]["queryOnly"]
    assert scenario["steps"][0]["checks"][0]["bodyFields"] == {"title":"TrialA731"}
    result = node("""
      const {replay}=require('./tools/function-runtime');
      const s=JSON.parse(process.argv[1]);
      const seeds=new Map([['POST /goods/list',{json:{data:[{title:'book'}]}}]]);
      const rt=replay(s,seeds);
      const page={evaluate:async()=>{}};
      (async()=>{
        await rt.begin(page,0);
        const held=rt.answer('POST /goods/list',{title:'TrialA731'});
        rt.hold(held.hold,async()=>{});
        await rt.begin(page,1);
        const next=rt.answer('POST /goods/list',{title:'TrialB732'});
        const retry=await rt.resumeSearch(page,()=>{throw Error('unexpected retry')});
        await rt.release(held.hold);
        const order=[held.body.data[0].title,next.body.data[0].title,retry,seeds.get('POST /goods/list').json.data[0].title];
        delete s.fixture.queryOnly;
        try{replay(s,seeds)}catch(e){order.push(e.message)}
        console.log(JSON.stringify(order));
      })()
    """, json.dumps(scenario))
    assert result[:4] == ["TrialA731", "TrialB732", False, "book"]
    assert "id" in result[4]
    with pytest.raises(ValueError, match="read can be held"):
        compile_plan(plans[1], {"find": query}, bindings, models,
                     [dict(actions=["entry"], checks=[dict(request=endpoint)], respond=[dict(endpoint=endpoint, hold="bad")])]*3)


@pytest.mark.parametrize("queued", [False, True])
def test_serialized_query_only_retries_if_the_app_has_not_sent_b(queued):
    result = node("""
      const {replay}=require('./tools/function-runtime');
      const q='GET /items';
      const rt=replay({fixture:{queryOnly:true,list:q,items:'data'},steps:[{respond:[{endpoint:q,hold:'first-search'}]},{respond:[]}]},
        new Map([[q,{json:{data:[{name:'a'}]}}]]));
      const page={evaluate:async()=>{}};
      (async()=>{
        await rt.begin(page,0);
        const a=rt.answer(q);
        rt.hold(a.hold,async()=>{if(process.argv[1]==='yes')rt.answer(q)});
        await rt.begin(page,1);
        const retry=await rt.resumeSearch(page,async()=>{});
        await rt.release('first-search');
        console.log(JSON.stringify([retry,rt.trace().searchGuard,rt.trace().unused]));
      })();
    ""","yes" if queued else "no")
    assert result == [not queued, "queued" if queued else "retry-after-completion", []]


def test_conditional_write_requires_same_form_and_list_resource(tmp_path):
    (tmp_path/"api.ts").write_text("export function update(data) {return request({url:'items',method:'put',data})}")
    (tmp_path/"component.ts").write_text("""
      import { update } from './api'
      function save() {const fn = form.id === undefined ? create : update; fn(form)}
      function other() {const fn = form.id === undefined ? create : update; fn(another)}
    """)
    found = node("""
      const m=require('./tools/function-effects').analyseValues(process.argv[1])('component.ts');
      console.log(JSON.stringify([m.updateFor('save','GET /api/items'),m.updateFor('save','GET /api/otheritems'),
        m.updateFor('other','GET /api/items')]));
    """,str(tmp_path))
    assert found[0]["api"] == "PUT /api/items" and found[1:] == [None, None]


def test_matching_api_on_another_page_does_not_connect_functions():
    edges = node("""
      const {dependencies}=require('./tools/function-graph');
      const create={id:'add',route:'/roles',op:'create',api:'POST /roles',apis:[],writes:[],predicates:[]};
      const query={id:'query',route:'/roles',op:'query',api:'GET /roles',apis:[],writes:[],predicates:[]};
      const other={...create,id:'user',route:'/users',apis:['GET /roles/options']};
      const controls={overlays:[]};
      console.log(JSON.stringify(dependencies([create,query,other],{add:controls,query:controls,user:controls})));
    """)
    assert [(e["from"], e["to"], e["type"]) for e in edges] == [("add", "query", "affects")]


def test_recovery_never_counts_as_a_reordered_result(tmp_path):
    from scripts.function_pipeline import summarize
    graph = {"functions": [], "edges": []}
    point = dict(function="q", outcome="open", checks=[dict(ok=True)])
    steps = [dict(respond=[dict(payload="search-result",hold="first-search")])]
    case = dict(id="x", why="race", scenario=dict(steps=steps))
    report = dict(id="function:x",trace=dict(checkpoints=[point],searchGuard="disabled"))
    data = summarize(graph, {"/": [case]}, [dict(route="/",candidates=[report])], [], tmp_path)
    assert data["searchTiming"] == {"recovery": 1}
    assert data["results"][0]["searchTiming"] == "recovery"


def test_result_column_must_have_one_fixed_position():
    positions = node("""
      const {columnOf}=require('./tools/function-search');
      const column = '<el-table-column prop="username"/>';
      const find = body=>columnOf('<template><el-table>'+body+'</el-table></template>', 'username');
      console.log(JSON.stringify([find('<el-table-column type="selection"/>'+column),
        find('<el-table-column v-if="maybe"/>'+column),find(column+column),
        find(column+'<el-table-column fixed="right"/>')]));
    """)
    assert positions == [2, None, None, None]


@pytest.mark.parametrize("method,fields", [("GET", "queryFields"), ("POST", "bodyFields")])
def test_failed_search_keeps_control_and_retries_same_query(method, fields):
    from scripts.depth_budget import select
    endpoint = method + " /products"
    query = dict(id="q", op="query", route="/list", label="Search", api=endpoint, evidence=[])
    graph = dict(functions=[query], edges=[], collections={"/list": dict(endpoint=endpoint, items="rows")})
    bindings = {"q": dict(entry="go", buttons={"go": dict(action=dict(click="#go"))},
                          search=[dict(key="name", selector="#q")])}
    plans = plan_rules(graph)
    models = infer_fixtures(graph, bindings)
    cases = [compile_plan(p, {"q":query}, bindings, models) for p in plans]
    assert [p["kind"] for p in plans] == ["search-ordered", "search-late", "search-failure"]
    first, failed, retry = cases[2]["scenario"]["steps"]
    assert first["checks"][0][fields] == {"name": "TrialA731"}
    assert failed["checks"][0][fields] == retry["checks"][0][fields] == {"name": "TrialB732"}
    assert failed["respond"][0]["status"] == 500 and failed["respond"][0]["required"]
    assert "TrialA731" in failed["checks"][-1]["staleWithoutFeedback"]
    assert retry["respond"][0]["marker"] == {"name": "TrialB732"}
    assert [c["id"] for c in select(plans, bindings, {"/list": cases}, 2)[0]["/list"]] == [p["id"] for p in plans[:2]]
    assert select(plans, bindings, {"/list": cases[1:]}, 3)[0] == {}
