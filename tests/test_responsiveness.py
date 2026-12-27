import subprocess

def test_unresponsive_requires_two_probes(skill_root):
    subprocess.run(['node','-e',"""
      const {monitor} = require('./tools/responsiveness');
      const assert = require('node:assert/strict');
      const sleep = ms => new Promise(r=>setTimeout(r,ms));
      (async () => {
        let count = 0, alerts = 0;
        const never = new Promise(()=>{});
        const page = { isClosed:()=>false, evaluate:()=>{count++;return never;} };
        const watch = () => monitor(page,()=>alerts++,{start:1,timeout:15});
        let stop = watch();
        await sleep(70); stop();
        assert.equal(alerts,1); assert.equal(count,2);
        page.evaluate = () => count++===2 ? never : Promise.reject(new Error('navigation'));
        stop = watch();
        await sleep(60); stop();
        assert.equal(alerts,1);
        page.evaluate = () => never;
        stop = watch(); stop();
        await sleep(60); assert.equal(alerts,1);
      })().catch(e=>{console.error(e);process.exitCode=1});
    """], check=True, cwd=skill_root)
