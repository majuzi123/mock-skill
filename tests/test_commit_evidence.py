import subprocess

def test_mock_response_and_conservative_evidence(skill_root):
    subprocess.run(['node', '-e', """
    const assert = require('node:assert/strict');
    const {createReply, finding} = require('./tools/commit-evidence');
    const {check} = require('./tools/relations');
    const envelope = {code: 200, data:null};
    assert.deepEqual(createReply(envelope,{key:'', name:'test'}),{code:200, data:{key:100000001}});
    assert.deepEqual(createReply(envelope,{id:null}),{code:200, data:{id:100000001}});
    assert.equal(envelope.data,null);
    assert.equal(createReply(envelope,{name:''}),undefined);
    assert.equal(createReply(envelope,{key:42}),undefined);
    assert.equal(createReply({}, {key:''}),undefined);
    const event = { fields:2, empty:2, closed:true, success:true, moreRows:true, moreUnnamed:true, mockedWrites:['POST /create'] };
    const c = { id:'A', hasActions:true, commitEvidence:event };
    const page = { candidates:[c], states:[{id:'c02', from:['B','A']}] };
    const result = check(page);
    assert.equal(result.length,1);
    assert.equal(result[0].state,'c02');
    assert.equal(result[0].relation,'blank-form-success');
    for (const update of [{fields:0},{closed:false},{empty:1},{success:false},{moreRows:false},{moreUnnamed:false},{mockedWrites:[]}])
      assert.equal(finding({...c,commitEvidence:{...event,...update}}),undefined);
    assert.equal(finding({...c,kind:'click-then'}),undefined);
    assert.equal(finding({...c,actionErrors:['timeout']}),undefined);
    assert.ok(finding({...c,commitEvidence:{...event,moreRows:false,placeholder:true}}));
    """], cwd=skill_root, check=True)

def test_only_match_the_actual_failed_submit(skill_root):
    subprocess.run(['node','-e',"""
    const assert = require('node:assert/strict');
    const {pairs} = require('./tools/commit-evidence');
    const {check} = require('./tools/relations');
    const ok = {id:'a',hasActions:true,commitEvidence:{fields:2,empty:0,success:true,closed:true,mockedWrites:['POST /save']}};
    const bad = {id:'b',hasActions:true,controlId:'a',commitEvidence:{...ok.commitEvidence,mockedWrites:[],failedWrites:['POST /save']}};
    const page = {candidates:[ok,bad],states:[{id:'c02',from:['a','b']}]};
    assert.equal(check(page)[0].relation,'success-on-write-error');
    assert.equal(pairs([bad]).size,0);
    assert.equal(pairs([ok,{...bad,actionErrors:['timeout']}]).size,0);
    for (const patch of [{failedWrites:['POST /list']},{mockedWrites:['POST /save']},{empty:2},{success:false}]) {
      const trial = {...bad,commitEvidence:{...bad.commitEvidence,...patch}};
      assert.deepEqual(check({...page,candidates:[ok,trial]}),[]);
    }
    """],cwd=skill_root,check=True)
