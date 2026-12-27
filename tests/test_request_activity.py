import subprocess

def test_activity_requires_abnormal_blank_and_repetition(skill_root):
    subprocess.run(['node', '-e', """
    const assert = require('node:assert/strict');
    const {counter} = require('./tools/request-activity');
    const {check} = require('./tools/relations');
    let now = 1000;
    const events = counter(() => now);
    for (let i=0; i<6; ++i) { events.tick(); now += 100; }
    const key = 'GET /list';
    const requestActivity = { ...events.read(), baselineCount:1 };
    assert.deepEqual(requestActivity, { count:6, spanMs:500, baselineCount:1 });
    assert.equal(events.busy(1),false);
    for (let i=0; i<32; ++i) { events.tick(); now+=10; }
    assert.equal(events.busy(1),true);
    assert.equal(events.busy(8),false);
    now+=500;
    assert.equal(events.busy(1),false);
    const c = { id:'empty GET /list data', mutation:'body', key, kind:'empty', requestActivity };
    const base = { id:'baseline', from:[], checks:{textLen:100} };
    const state = { id:'c02', from:['timeout GET /list',c.id], checks:{textLen:0}, problems:[{check:'blank'}] };
    function probe(item, changed=state) {
      return check({candidates:[item], states:[base,changed]}).filter(f => f.relation === 'blank-repeated-requests');
    }
    assert.equal(probe(c)[0].state,'c02');
    for (const update of [{count:2},{spanMs:30},{baselineCount:null},{baselineCount:5}])
      assert.equal(probe({...c,requestActivity:{...requestActivity,...update}}).length,0);
    assert.equal(probe(c,{...state,messages:['error']}).length,0);
    assert.equal(probe(c,{...state,checks:{textLen:3}}).length,0);
    assert.equal(probe({...c,hasActions:true}).length,0);
    """], cwd=skill_root, check=True)


def test_loading_resets_after_activity_or_retry(skill_root):
    subprocess.run(['node','-e',"""
      const assert = require('node:assert/strict');
      const tracker = require('./tools/request-activity').loadingTracker();
      tracker.sample(0,true,true);
      tracker.sample(3000,true,true);
      assert.equal(tracker.duration(),0);
      tracker.complete();
      tracker.sample(3100,true,true);
      tracker.sample(5100,true,true);
      assert.equal(tracker.duration(),2000);
      tracker.sample(5200,true,false);
      assert.equal(tracker.duration(),0);
      tracker.sample(5300,true,true);
      tracker.complete();
      tracker.sample(7200,true,true);
      assert.equal(tracker.duration(),0);
      tracker.sample(9000,false,true);
      assert.equal(tracker.duration(),0);
    """],cwd=skill_root, check=True)


def test_repeated_probe_needs_an_ongoing_burst_and_same_error(skill_root):
    subprocess.run(['node','-e',"""
    const assert = require('node:assert/strict');
    const {repeatedProbe} = require('./tools/request-activity');
    async function run(delta, after, active = true) {
      let count = 40, second = false;
      const vt = {now: 0};
      const page = { clock:{fastForward:async ms => assert.equal(ms,1000)}, waitForTimeout: async ms => { assert.equal(ms,500); count += delta; second = true; } };
      const probe = repeatedProbe(page, () => !second || active, () => ({count}),
        async () => second ? after : 'error', vt);
      const decision = await probe();
      assert.equal(vt.now,1000);
      assert.equal(await probe(),false);
      return decision;
    }
    (async () => {
      assert.equal(await run(10,'error'), true);
      assert.equal(await run(10,'recovered'), false);
      assert.equal(await run(10,null), false);
      assert.equal(await run(1,'error'), false);
      assert.equal(await run(20,'error',false), false);
    })().catch(e=>{console.error(e); process.exitCode=1});
    """], cwd=skill_root,check=True)


def test_slow_burst_can_resume_without_fast_forwarding_twice(skill_root):
    subprocess.run(['node','-e',"""
    const assert = require('node:assert/strict');
    const {repeatedProbe} = require('./tools/request-activity');
    async function trial(after, elapsed, expected) {
      let count = 40, busy = true, text = 'error', advances = 0, pauses = 0, now = 0;
      const page = {clock:{fastForward:async () => advances++},waitForTimeout:async () => {
        pauses++; busy=false; count+=5; now+=500;
      }};
      const vt={now:0};
      const probe=repeatedProbe(page,()=>busy,()=>({count}),async()=>text,vt,()=>now);
      assert.equal(await probe(),false);
      count+=2; busy=true; text=after; now+=elapsed;
      assert.equal(await probe(),false);
      count+=12;
      assert.equal(await probe(),expected);
      text='error'; count+=20;
      assert.equal(await probe(),false);
      assert.deepEqual([advances,pauses,vt.now],[1,1,1000]);
    }
    (async()=>{
      await trial('error',200,true);
      await trial('other',200,false);
      await trial(null,200,false);
      await trial('error',6000,false);
    })().catch(e=>{console.error(e);process.exitCode=1});
    """],cwd=skill_root,check=True)
