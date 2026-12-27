import subprocess
from types import SimpleNamespace


def test_session_requires_same_scope_private_regular_file_and_fresh_cookies(skill_root,tmp_path):
    subprocess.run(['node','-e',r"""
      const assert=require('node:assert/strict');
      const fs=require('node:fs');
      const {sessionPath,readSession}=require('./tools/session-cache');
      const dir=process.argv[1];
      const cfg={base:'http://localhost',login:{url:'http://localhost/login'}};
      const session=sessionPath(dir,cfg,true);
      const state={cookies:[{expires:-1}],origins:[]};
      assert.equal(readSession(session),undefined);
      assert.equal(sessionPath(dir,{},true),undefined);
      fs.writeFileSync(session,JSON.stringify(state),{mode:0o600});
      assert.deepEqual(readSession(session),state);
      assert.equal(readSession(sessionPath(dir,cfg,false)),undefined);
      assert.equal(readSession(sessionPath(dir,{...cfg,login:{...cfg.login,wait:99}},true)),undefined);
      process.env.PW_CHANNEL='different-browser';
      assert.equal(readSession(sessionPath(dir,cfg,true)),undefined);
      fs.symlinkSync(session,session+'-other');
      assert.equal(readSession(session+'-other'),undefined);
      fs.chmodSync(session,0o640);
      assert.equal(readSession(session),undefined);
      fs.chmodSync(session,0o600);
      fs.writeFileSync(session,JSON.stringify({cookies:[{expires:Date.now()/1000+10}],origins:[]}));
      assert.equal(readSession(session),undefined);
      fs.writeFileSync(session,'[');
      assert.equal(readSession(session),undefined);
    """,tmp_path],cwd=skill_root,check=True)


def test_link_probe_invocation_opt_in_and_version_limited(skill_root,tmp_path):
    from main import Pipeline
    pipe=Pipeline.__new__(Pipeline)
    pipe.args=SimpleNamespace(legacy=False,verify_links=False,jobs=1)
    pipe.root=pipe.pages_json=pipe.rec=pipe.inv=pipe.graph=pipe.explore_cfg=tmp_path
    pipe.probe=pipe.flow=tmp_path/'summary.json'
    pipe.probe.write_text('{"summary":{}}')
    pipe.pages=['/alpha']
    pipe.render_cache=lambda:tmp_path
    pipe.ready_marks=tmp_path
    calls=[]
    pipe.node=lambda *args:calls.append(args)
    def enabled():
        pipe.step_links()
        assert calls[-1][1]=='click-probe.js'
        return '--cache-dir' in calls[-1]
    assert not enabled()
    pipe.args.reuse_probe_login=True
    assert enabled()
    pipe.args.verify_links=True
    assert not enabled()
    pipe.args.verify_links=False
    pipe.pages.append('/beta')
    assert not enabled()
    pipe.pages.pop()
    pipe.ready_marks=tmp_path/'old'
    assert not enabled()


def test_empty_or_redirected_reference_cannot_prove_fields_absent(skill_root):
    subprocess.run(['node','-e',r"""
      const assert=require('node:assert/strict');
      const {validReference}=require('./tools/click-probe');
      const baseline={baselineUnits:['u1','u2'], finalUrl:'http://localhost/#/page'};
      const ref={ok:true, unitsBefore:['u1'], finalUrl:baseline.finalUrl};
      assert.ok(validReference(ref,baseline));
      assert.ok(!validReference({...ref,ok:false},baseline));
      assert.ok(!validReference({...ref,unitsBefore:[]},baseline));
      assert.ok(!validReference({...ref,unitsBefore:[]},{}));
      assert.ok(!validReference({...ref,unitsBefore:['u9']},baseline));
      assert.ok(!validReference({...ref,finalUrl:'http://localhost/#/login'},baseline));
    """],cwd=skill_root,check=True)
