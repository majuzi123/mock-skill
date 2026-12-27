"""Source evidence, grounding boundaries and replay of actual request data."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.function_context import exploration_context, source_context
from scripts.function_pipeline import compile_plan, run
from test_functions import node


def test_planning_uses_only_verified_local_observations():
    graph = dict(functions=[dict(id="edit", route="/a", op="update"), dict(id="b", route="/b", op="query")])
    a = dict(function="edit", outcome="failure", uxChecks={"draft-lost": False}, messages=["private"])
    broken = dict(a, uxChecks={"duplicate-write": True})
    b = dict(function="b", outcome="open", uxChecks={"busy": True})
    rows = [dict(route="/a", status=status, trace=dict(checkpoints=points))
            for status, points in [("pass", [a]), ("inconclusive", [broken]), ("candidate", [broken, b])]]
    context = exploration_context(graph, [dict(kind="retry", steps=[a, a])], dict(results=rows))
    assert context["ruleIntents"] == {"retry": [["edit"]]}
    assert context["exercised"] == [(("edit", "failure"),)]
    assert "draft-lost" not in context["unobserved"]["edit"]
    assert "duplicate-write" in context["unobserved"]["edit"] and "busy" in context["unobserved"]["b"]
    assert "private" not in json.dumps(context)


def test_context_is_local_bounded_and_follows_referenced_handlers(tmp_path):
    root = tmp_path / 'demo'
    src = root / 'src'
    src.mkdir(parents=True)
    (src / 'Page.vue').write_text("""<template>
<input v-model="form.name" />
<button @click="save">ok</button>
</template>
<script setup>
import api from './api'
const rules = {name: {required: true}}
function save() { send(form) }
function send(value) { api.post(value) }
function unrelated() { otherAction() }
</script>""")
    (src / 'api.ts').write_text('export const route = "/orders"')
    (tmp_path / 'elsewhere.ts').write_text('unrelated file')
    (src / 'other.ts').symlink_to(tmp_path / 'elsewhere.ts')
    refs = [{'id': 'a', 'route': '/p', 'evidence': [{'line': 3, 'handler': 'save'},
             {'file': 'src/other.ts', 'line': 1}, {'file': '../elsewhere.ts', 'line': 1}]}]
    args = root, {'/p': 'src/Page.vue'}, refs, {'a': {}}, {}
    context = source_context(*args)
    text = '\n'.join(e['text'] for e in context['snippets'])
    assert 'api.post(value)' in text and 'required: true' in text and '/orders' in text
    assert 'unrelated file' not in text
    small = source_context(*args, max_chars=20)
    assert sum(len(s['text']) for s in small['snippets']) == 20 and small['truncated']


def test_route_scoped_grounding_preserves_budget_and_tracks_origin(tmp_path):
    snapshot = tmp_path / 'snapshot'
    folder = snapshot / 'functional'
    folder.mkdir(parents=True)
    pages = {f'/{name}': f'{name}.vue' for name in 'AB'}
    functions, bindings, plans = [], {}, []
    for f, route in zip('AB', pages):
        (tmp_path / pages[route]).write_text(f'<input v-model="model{f}"/>')
        functions.append(dict(id=f, route=route, op='query', evidence=[dict(line=1,file=pages[route])]))
        bindings[f] = dict(entry='btn', buttons={'btn': {'action': {'click': f}}})
        plans.append(dict(id=f, ground=True, hypothesis='refresh', steps=[dict(function=f, outcome='open')]*2))
    for name, payload in [('input', dict(root=str(tmp_path), pages=pages)), ('functions', dict(functions=functions, edges=[])),
                          ('bindings', bindings), ('plans', plans)]:
        (folder / (name+'.json')).write_text(json.dumps(payload))
    calls = []
    def agent(step, prompt, done, what):
        d = json.loads(prompt.with_suffix('.json').read_text())
        f, = d['bindings']
        assert step == 'functional-ground' and set(d['models']) == {'/'+f}
        assert [n['id'] for n in d['functions']] == [f]
        assert [s['file'] for s in d['source']['snippets']] == [pages['/'+f]]
        assert 'grounding' in d['reasons'][f]
        calls.append(f)
        Path(what).write_text(json.dumps({f: [dict(actions=['entry'],checks=[dict(selector='input',visible=True)])]*2}))
    args = SimpleNamespace(limit=1,jobs=1,route=None,from_graph=snapshot,stage='plan',model=None,
                           strategy='llm',plans=folder/'plans.json')
    assert run(SimpleNamespace(args=args,root=tmp_path,out=tmp_path,pages=pages,llm=agent)) == 0
    assert calls == ['A','B']
    assert [r['expandedBy'] for r in json.loads((tmp_path/'functional/grounding.json').read_text())] == ['llm','llm']


def test_actual_submitted_fields_flow_to_list_and_preview_only_on_success():
    result = node("""
    const {replay} = require('./tools/function-runtime');
    const key='POST /items';
    const write={endpoint:key,copyFields:['name'],insertId:'new'};
    const check={request:key,bodyFields:{name:'new label'}};
    const steps=[{respond:[{...write,status:500}]},{respond:[write],checks:[check,{...check,bodyFields:{name:'wrong'}}]},
      {respond:[{endpoint:'GET /items/{}/view',payload:'row'}],checks:[{request:'GET /items',queryFields:{q:'new label'}}]}];
    const seeds=new Map([['GET /items',{json:{code:0,data:{list:[{id:'1',code:'ADMIN'},{id:'2',code:'USER'}]}}}]]);
    const rt=replay({fixture:{inferred:true,list:'GET /items',items:'list',
      rowWhere:{field:'code',value:'ADMIN',equals:false}},steps},seeds);
    const page={evaluate:async()=>[],screenshot:async()=>{}};
    (async()=>{
      await rt.begin(page,0);
      rt.answer(key,{name:'failed'});
      const old=rt.trace().objectId;
      await rt.begin(page,1);
      rt.answer(key,{name:'new label',other:'NOT_RECORDED'});
      await rt.checkpoint(page,1,'.','c1');
      await rt.begin(page,2);
      const list=rt.answer('GET /items',null,{q:'new label'}).body.data.list;
      const view=rt.answer('GET /items/new/view').body.data;
      await rt.checkpoint(page,2,'.','c1');
      console.log(JSON.stringify({list,view,old,trace:rt.trace()}));
    })();
    """)
    assert result['old'] == '2'
    assert result['list'] == [result['view']] == [dict(id='new',name='new label')]
    assert [c['ok'] for p in result['trace']['checkpoints'] for c in p['checks']] == [True,False,True]
    assert 'NOT_RECORDED' not in json.dumps(result)


def test_saved_selection_does_not_leak_across_scenarios_or_failed_writes():
    data = node("""
      const {replay}=require('./tools/function-runtime');
      const seeds=new Map([['GET /items',{json:{data:{rows:[{id:1}]}}}]]);
      const simulate=async status=>{
        const rt=replay({fixture:{inferred:true,list:'GET /items',items:'rows'},
          steps:[{respond:[{endpoint:'PUT /items/1',status,saveAs:'v'},
                           {endpoint:'GET /items/1',payload:'saved',readFrom:'v'}]}]},seeds);
        await rt.begin({evaluate:async()=>{}},0);
        rt.answer('PUT /items/1',[3,4]);
        return rt.answer('GET /items/1');
      };
      (async()=>console.log(JSON.stringify([await simulate(200),await simulate(500)])))();
    """)
    assert data[0]['body']['data'] == [3,4] and data[1]['abort']


@pytest.mark.parametrize('response', [dict(copyFields=['id']), dict(copyFields=['__proto__']),
                                      dict(insertId='1'), dict(payload='saved')])
def test_reject_invalid_grounded_write(response):
    api = 'POST /items'
    nodes = {'a':dict(route='/p',op='create',api=api)}
    plan = dict(id='a',hypothesis='add',steps=[dict(function='a',outcome='success')]*2)
    step = dict(actions=['entry'],respond=[dict(endpoint=api,**response)],
                checks=[dict(request=api),dict(message='saved')])
    with pytest.raises(ValueError,match='copyFields|saved payload'):
        compile_plan(plan,nodes,{'a':dict(entry='b',buttons={'b':{'action':{'click':'create'}}})},
                     {'/p':dict(items='list',list='GET /items')},[step,step])
