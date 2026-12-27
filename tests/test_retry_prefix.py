import subprocess


def test_retry_requires_exact_prefix_and_a_clean_independent_snapshot(skill_root):
    subprocess.run(["node", "-e", """
    const assert = require('node:assert/strict');
    const {retryGroups, snapshot} = require('./tools/function-prefix');
    const cases = ['stop','continue'].map(id => {
      const steps = [{function:'f', outcome:'open',checks:[]},
        {function:'f',outcome:'failure',checks:[{selector:'input',visible:true}],respond:[{status:500}]}];
      const actions = [{begin:0},{click:'new'},{checkpoint:0},{begin:1},{click:'save'},{checkpoint:1}];
      const scenario = {fixture:{inferred:true,initial:{}},budgetGroup:id,steps};
      if (id==='stop') scenario.writeProbe='create-failure';
      else {
        scenario.writeRetry='create-retry';
        steps.push({function:'f',outcome:'success',respond:[{status:200}]});
        actions.push({begin:2},{click:'save'},{checkpoint:2});
      }
      return {id:'function:'+id,source:'function',mutate:{scenario,actions}};
    });
    cases[0].mutate.scenario.budgetGroup='success-control';
    const risks = {stop:'create',continue:'R07'};
    assert.equal(retryGroups(cases, risks).size,2);
    for (const change of [
      c=>c.actions[1].click='other', c=>c.scenario.steps[1].respond[0].status=403,
      c=>c.scenario.steps[1].checks[0].visible=false, c=>c.scenario.fixture.initial.id=2,
      c=>c.scenario.budgetGroup='stop', c=>c.scenario.parent='parent'
    ]) {
      const changed = structuredClone(cases);
      change(changed[1].mutate);
      assert.equal(retryGroups(changed, risks).size,0);
    }
    const t = {blocked:[],unused:[{step:2}],requests:[],checkpoints:[
      {checks:[]}, {checks:[{ok:true}],ux:{settled:true}}]};
    const expected=['AxiosError: Request failed with status code 500'];
    assert.equal(snapshot(t,expected),null);
    const withFailure={...t,requests:[{step:1,finishedAtStep:1,via:'mock',status:500}]};
    assert(snapshot(withFailure,expected));
    assert.equal(snapshot(withFailure,['TypeError: missing']),null);
    const first = snapshot(t);
    assert.deepEqual(first.unused,[]);
    t.requests.push({step:2});
    t.checkpoints[1].checks[0].ok=false;
    assert.equal(first.checkpoints[1].checks[0].ok,true);
    assert.deepEqual(first.requests,[]);
    assert.equal(snapshot(t),null);
    for (const change of [x=>x.unused.push({step:1}),x=>x.blocked.push({}),x=>x.checkpoints[1].ux.settled=false]) {
      const changed=structuredClone(first);
      change(changed);
      assert.equal(snapshot(changed),null);
    }
    """], cwd=skill_root,check=True)
