import subprocess

from scripts import function_exploration as explore
from scripts.semantic_paths import write_probes, write_path


def test_write_rules_require_a_confirmed_dialog_and_one_record():
    graph = dict(functions=[dict(id="d", route="/", op="delete", api="DELETE /list/{}"),
                            dict(id="n", route="/", op="create", api="POST /list")],
                 collections={"/": {"endpoint": "GET /list"}})
    bindings = {"d": dict(entry="b", edges=[], buttons={"b": {"action": {"click": '.delete:not([disabled]):not(.is-disabled):not([aria-disabled="true"])'}}}),
                "n": dict(entry="a", inputs=[{}], submit="s")}
    kinds = []
    add = lambda k, *_: kinds.append(k)
    write_probes(graph, bindings, add)
    assert kinds == ["create-ok", "create-failure"]
    bindings["d"]["edges"].append(dict(button="b", needs=["confirmation box: OK"]))
    write_probes(graph, bindings, add)
    assert kinds[2:5] == ["delete-ok", "delete-cancel", "delete-failure"]
    nodes = {f["id"]: f for f in graph["functions"]}
    model = dict(inferred=True, responses=dict(success=dict(status=200), failure=dict(status=500)))
    for outcome in ("cancel", "failure", "ok"):
        plan = dict(kind="delete-" + outcome, steps=[dict(function="d", outcome="open"),
                    dict(function="d", outcome="success" if outcome == "ok" else outcome)])
        start, end = write_path(plan, nodes, bindings, model)
        assert start["checks"][1]["count"] == 0
        assert start["checks"][2] == dict(selector=".delete", visible=True)
        assert end["checks"][-1]["selector"] == ".delete"
        assert bool(end["respond"][0].get("remove")) == (outcome == "ok")
        assert end["checks"][-1]["visible"] == (outcome != "ok")
        assert end["checks"][0].get("count", 1) == int(outcome != "cancel")


def test_followups_only_enter_results_after_activation():
    plans = [dict(id="a", kind="search-ordered"), dict(id="b", kind="search-late")]
    cases = [dict(id=p["id"], scenario=dict(fixture={"queryOnly": True}, budgetGroup="a", steps=[
        dict(function="f", outcome="success", respond=[{}], checks=[dict(value="b"), dict(visible=True),
            dict(visible=False)]) for _ in range(3)])) for p in plans]
    routes = explore.prepare(plans, {"/": cases}, 0)
    assert explore.include(routes, {}, plans, {"/": cases}) == {}
    assert len(cases) == len(plans) == 2
    controls = explore.include(routes, {"/": dict(activated=["b"])}, plans, {"/": cases})
    assert controls == {"feedback-b-1": "feedback-b-0"}
    assert len(cases) == len(plans) == 4
    assert cases[0]["scenario"]["steps"][1]["respond"] == [{}]
    variant = cases[-1]["scenario"]
    assert variant["steps"][1]["respond"][0]["emptyResult"]
    assert variant["steps"][2]["checks"][0] == dict(value="b")
    assert not any(c.get("visible") for c in variant["steps"][2]["checks"])


def test_differences_require_a_passing_control_and_matching_steps():
    def row(name, sent):
        requests = [dict(step=0, via="mock", key="POST /x")] * sent
        point = dict(function="f", checks=[], messages=[dict(text=name)])
        return dict(route="/", id=name, status="pass", trace=dict(checkpoints=[point], requests=requests))
    a, b = row("a", 1), row("b", 2)
    def compare():
        return explore.compare([a, b], {"b": "a"})
    pair, = compare()
    assert pair["changes"][0]["delta"]["requests"] == [{"POST /x": 1}, {"POST /x": 2}]
    assert b["status"] == "pass"
    a["status"] = "candidate"
    assert compare() == []
    a["status"] = "pass"
    b["trace"]["checkpoints"][0]["function"] = "other"
    assert compare() == []


def test_scheduler_requires_specific_failures_and_whole_pair_slots(skill_root):
    subprocess.run(["node", "-e", """
    const assert = require('node:assert/strict');
    const {create} = require('./tools/function-scheduler');
    function run(limit, invalid, failControl, failSearch, saved=false) {
      const c = (id, group) => ({id:'function:'+id, mutate:{actions:[{}],
        scenario:{budgetGroup:group, steps:Array(3).fill({function:'q'})}}});
      const cases = [c('low','low'), c('a','a'), c('b','a')];
      const spec = {limit, risks:{low:'other',a:'R09',b:'R09'}, triggers:[
        {signal:'stale-search', parent:'b',control:'a',pair:[c('d','d'),c('e','d')]}]};
      if(saved) spec.triggers[0].pair[0].id='low';
      const s = create(spec, cases, pair => cases.push(...pair));
      const result = failure => ({trace:{checkpoints:[{checks:[]},{checks:[]},
        {checks:failure?[{check:{visible:false},actual:true,ok:false}]:[]}]}});
      assert.equal(s.take(),1);
      assert.equal(s.take(),2);
      s.complete(2, {...result(failSearch),actionErrors:invalid?['failed']:[]},5000);
      s.complete(1, result(failControl),500);
      return [s.report.activated.length, s.take(), s.take(), s.take()];
    }
    assert.deepEqual(run(0,false,false,true), [1,3,4,0]);
    assert.deepEqual(run(0,false,false,true,true), [0,0,undefined,undefined]);
    for (const opts of [[4,false,false,true],[5,true,false,true],[5,false,true,true],[5,false,false,false]])
      assert.deepEqual(run(...opts), [0,0,undefined,undefined]);
    """], cwd=skill_root, check=True)


def test_replay_empty_search_and_delete_are_isolated(skill_root):
    subprocess.run(["node", "-e", """
    const assert = require('node:assert/strict');
    const {replay} = require('./tools/function-runtime');
    (async () => {
      const list = 'GET /x', seed = {data:{items:[{id:2,name:'seed'}],total:1}};
      const fixture = {inferred:true,list,items:'items',total:'total'};
      const steps = [{respond:[{endpoint:list,payload:'search-result',marker:{name:'B'},emptyResult:true}]},
        {respond:[{endpoint:'DELETE /x/{}',status:200,remove:true}]}];
      const r = replay({fixture,steps}, new Map([[list,{json:seed}]])), page={evaluate:async()=>{}};
      await r.begin(page,0);
      assert.deepEqual(r.answer(list).body.data,{items:[],total:0});
      await r.begin(page,1);
      assert.equal(r.answer('DELETE /x/3').abort,true);
      assert.deepEqual(r.answer(list).body,seed);
      r.answer('DELETE /x/2');
      assert.deepEqual(r.answer(list).body.data,{items:[],total:0});
      assert.equal(seed.data.total,1);
    })().catch(e=>{console.error(e);process.exitCode=1});
    """], cwd=skill_root, check=True)


def test_only_related_empty_result_regressions_are_combined():
    def row(key, selector="A", **kw):
        return dict(id=key, issueId=key, status="candidate", route="/", searchTiming="reordered",
                    failed=[dict(check=dict(selector=selector, visible=False), actual=True)], **kw)
    rows = [row("late"), row("empty", parent="late", emptySearch=True),
            row("different", "B", parent="late", emptySearch=True), row("create", parent="late")]
    assert explore.families(rows) == {"late": ["late", "empty"], "different": ["different"], "create": ["create"]}


def test_prefix_reuse_excludes_changed_inputs_controls_and_side_effects(skill_root):
    subprocess.run(["node", "-e", """
    const assert = require('node:assert/strict');
    const {groups} = require('./tools/function-prefix');
    const make = id => ({
      source:'function', id:'function:'+id,
      mutate:{actions:[{begin:0},{click:'#action'},{checkpoint:0},{begin:1},{checkpoint:1}],
        scenario:{budgetGroup:id,fixture:{inferred:true, initial:{status:1}},steps:[
          {function:'save',outcome:'success',respond:[{status:200}],checks:[{message:'saved'}]},
          {function:id,outcome:'visible',respond:[],checks:[{selector:'#'+id,visible:true}]}]}}
    });
    const risks = {a:'R06',b:'R08'};
    const eligible = (b,r=risks) => groups([make('a'),b],r).size;
    assert.equal(eligible(make('b')),2);
    assert.equal(eligible(make('b'), {a:'R03',b:'R03'}),0);
    for (const change of [
      x => x.actions[1].click='#other',
      x => x.actions.splice(-1,0,{wait:1}),
      x => x.scenario.budgetGroup='a',
      x => x.scenario.fixture.initial.status=2,
      x => x.scenario.steps[0].respond[0].status=500,
      x => x.scenario.steps[0].checks[0].message='another',
      x => x.scenario.steps[1].outcome='cancel',
      x => x.scenario.steps[1].respond.push({pending:true}),
      x => x.scenario.steps[1].checks[0].value='other'
    ]) {
      const b=make('b'); change(b.mutate);
      assert.equal(eligible(b),0);
    }
    """], cwd=skill_root, check=True)


def test_guard_release_is_opt_in_and_replay_keeps_the_selected_read():
    steps = [dict(function='save', outcome='pending')] * 2
    cases = [dict(id=name, scenario=dict(steps=steps, budgetGroup='wait'), actions=actions)
             for name, actions in [('wait', [dict(wait=600)]), ('click', [dict(click='#save', optional=True)])]]
    plans = [dict(id='wait', kind='single-submit'), dict(id='click', kind='double-submit')]
    route = {'/a': cases}
    assert not explore.prepare(plans, route, 0)['/a']['triggers']
    prepared = explore.prepare(plans, route, 0, guard_release=True)
    assert explore.include(prepared, {'/a': {'activated': ['click']}}, plans, route) == {}
    assert len(cases) == 2
    decisions = {'/a': dict(activated=['guard-click'], releaseReads={'guard-click': 'GET /news'})}
    assert explore.include(prepared, decisions, plans, route) == {'feedback-guard-click-1': 'feedback-guard-click-0'}
    assert all(c['scenario']['delayedRead'] == 'GET /news' for c in cases[2:])
    assert all('delayedRead' not in c['scenario'] for c in cases[:2])


def test_guard_release_scheduler_requires_matching_completed_read_and_mask(skill_root):
    subprocess.run(['node', '-e', """
    const assert = require('node:assert/strict');
    const {create} = require('./tools/function-scheduler');
    function choose({guard='loading-mask', keys=['GET /news'], finish=-1, limit=0, failed=false}={}) {
      const steps = [{function:'f'},{function:'f'}];
      const candidate = id => ({id:'function:'+id, mutate:{actions:[{}],scenario:{steps,budgetGroup:'a'}}});
      const entries = [candidate('a'),candidate('b')];
      const spec = {risks:{}, limit, triggers:[{signal:'guard-release', token:'guard-b', control:'a',parent:'b',
        pair:['x','y'].map(id=>({id,scenario:{}}))}]};
      const s=create(spec,entries,pair=>entries.push(...pair.map(c=>candidate(c.id))));
      s.take();s.take();
      function result(mask, names) {
        return {trace:{requests:names.map(key=>({key,step:-1,finishedAtStep:finish,via:'seed',status:200})),
          checkpoints:[{checks:[]},{edit:{guard:mask},checks:failed?[{ok:false,check:{}}]:[]}]}};
      }
      s.complete(1,result(guard,keys),200);
      s.complete(0,result(null,['GET /news']),200);
      return s.report.activated;
    }
    assert.deepEqual(choose(),['guard-b']);
    for(const options of [{guard:'disabled'},{keys:[]},{keys:['GET /other']},{keys:['POST /news']},
      {keys:['GET /news','GET /extra']},{finish:0},{failed:true},{limit:3}])
      assert.deepEqual(choose(options),[]);
    """],cwd=skill_root,check=True)
