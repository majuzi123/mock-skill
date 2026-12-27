import subprocess

def test_order_preserves_ids_and_variety(skill_root):
    subprocess.run(['node', '-e', """
    const assert = require('node:assert/strict');
    const {rank} = require('./tools/risk-order');
    const candidates = [
      {kind:'shape-long', mutate:{key:'a'}},
      {kind:'shape-null', mutate:{key:'a'}},
      {kind:'shape-null', container:true, mutate:{key:'a'}},
      {kind:'shape-null', container:true, mutate:{key:'a'}},
      {kind:'shape-null', container:true, mutate:{key:'b'}},
      {id:'click "确 定"', mutate:{actions:[{click:'button'}]}},
    ];
    const before = JSON.stringify(candidates);
    const order = rank(candidates);
    assert.deepEqual(order.map(r=>r.index), [5,2,4,3,1,0]);
    assert.equal(JSON.stringify(candidates), before);
    assert.deepEqual(order,rank(candidates));
    """], cwd=skill_root, check=True)

def test_stop_only_repeated_values_on_the_same_path(skill_root):
    subprocess.run(['node', '-e', """
    const assert = require('node:assert/strict');
    const {variants, unchanged} = require('./tools/risk-order');
    const c = { kind:'shape-value', valuePath:'a', mutate:{ key:'GET /one' } };
    const cases = [c, c, {...c, valuePath:'b'}, {...c, mutate:{key:'GET /two'}}, c,
      {...c, target:'u12'}, {...c, kind:'shape-null'}, {...c, expect:{textMissing:'x'}}];
    assert.deepEqual([...variants(cases)], [[1,[0,4]]]);
    const run = {sameAsBase:{same:true}, checks:{ux:[]}, requestActivity:{count:1}, fp:{toastsEver:[]}, finalUrl:'/'};
    assert.ok(unchanged(run,run));
    for (const delta of [{errors:['err']},{requestActivity:{count:0}},{sameAsBase:null},
                         {fp:{toastsEver:['notice']}},{finalUrl:'/elsewhere'},{checks:{ux:[{}]}}])
      assert.ok(!unchanged({...run,...delta},run));
    """], cwd=skill_root, check=True)

def test_response_plan_requires_successful_identical_control(skill_root):
    subprocess.run(['node','-e',"""
    const assert = require('node:assert/strict');
    const {writeVariants,unused} = require('./tools/risk-order');
    const a = { kind:'click',source:'click',mutate:{kind:'none',actions:[{click:'button'}]} };
    const b = {...a,mutate:{...a.mutate,respond:[{endpoint:'POST /a'}]}};
    assert.deepEqual([...writeVariants([a,b,{...b,source:'llm'},{...b,expect:{}},
      {...b,mutate:{...b.mutate,actions:[{click:'different'}]}}])],[[1,{control:0,method:'POST'}]]);
    const run = {fp:{},unrecordedMethods:new Set(['GET'])};
    assert.ok(unused(run,'POST'));
    assert.ok(!unused(run,'GET'));
    assert.ok(!unused({...run,actionErrors:['timeout']},'POST'));
    assert.ok(!unused({...run,errors:['err']},'POST'));
    """],cwd=skill_root,check=True)
