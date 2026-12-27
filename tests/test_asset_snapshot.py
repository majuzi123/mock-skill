import subprocess
from types import SimpleNamespace


def test_snapshot_is_opt_in_and_scoped_to_marked_runs(tmp_path, skill_root):
    from main import Pipeline
    pipe = Pipeline.__new__(Pipeline)
    pipe.root = pipe.cache_root = pipe.inv = tmp_path
    pipe.args = SimpleNamespace(legacy=False, reuse_assets=False)
    assert '--reuse-assets' not in pipe.render_flags(True)
    assert '--share-timeouts' not in pipe.render_flags(True)
    assert '--bounded-screening' not in pipe.render_flags(True)
    assert '--stop-repeated-errors' not in pipe.render_flags(True)
    pipe.args.stop_repeated_errors = True
    assert '--stop-repeated-errors' in pipe.render_flags(True)
    assert '--stop-repeated-errors' not in pipe.render_flags(False)
    pipe.args.bounded_screening = True
    assert '--bounded-screening' in pipe.render_flags(True)
    assert '--bounded-screening' not in pipe.render_flags(False)
    pipe.args.share_timeouts = True
    assert '--share-timeouts' in pipe.render_flags(True)
    assert '--share-timeouts' not in pipe.render_flags(False)
    pipe.args.reuse_assets = True
    assert '--reuse-assets' not in pipe.render_flags(False)
    assert '--reuse-assets' in pipe.render_flags(True)
    pipe.args.legacy = True
    assert '--stop-repeated-errors' not in pipe.render_flags(True)
    assert '--reuse-assets' not in pipe.render_flags(True)


def test_snapshot_roundtrip_and_isolation(tmp_path, skill_root):
    subprocess.run(['node', '-e', """
      const assert = require('node:assert/strict');
      const fs = require('node:fs');
      const path = require('node:path');
      const dir = process.argv[1];
      const {snapshot} = require('./tools/asset-snapshot');
      const {assetCache} = require('./tools/render-control');
      const origin = 'http://local';
      const url = origin+'/app.js?v=45';
      const fresh = (scope='run',site=origin)=>snapshot(dir,scope,site);
      const script = {'content-type':'text/javascript; charset=utf-8'};
      const answer = {status:200,body:Buffer.from('ready'),headers:script};
      const s = fresh();
      for (const field of [{'set-cookie':'x'}, {'cache-control':'no-store'}, {'cache-control':'private'},
                           {vary:'*'}, {vary:'cookie'}, {vary:'authorization'}, {'content-type':'application/json'}]) {
        s.add(url,'script',{...answer,headers:{...script,...field}});
      }
      s.add('http://other/app.js','script',answer);
      s.add(url+'&token=1','script',answer);
      s.add(url,'xhr',answer);
      s.add(url,'script',{...answer,status:404});
      assert.equal(s.stats.added,0);
      s.add(origin+'/a.css','stylesheet',{...answer,headers:{'content-type':'text/css'}});
      s.add(origin+'/a.woff2','font',{...answer,headers:{'content-type':'font/woff2'}});
      assert.equal(s.stats.added,2);
      let fetched=0, body;
      const route={
        request:()=>({url:()=>url,resourceType:()=>'script'}),
        fetch:async()=>({status:()=>200,body:async()=>Buffer.from('js-'+(++fetched)),headers:()=>script}),
        fulfill:async response=>{body=response.body.toString()}
      };
      (async()=>{
        const first=assetCache(origin);
        await first.serve(route);
        first.useSnapshot(s);
        assert.equal(s.stats.added,2);
        await first.serve(route);
        assert.equal(body,'js-1');
        s.save();
        const file=path.join(dir,fs.readdirSync(dir)[0]);
        assert.equal(fs.statSync(file).mode&0o077,0);
        const again=fresh();
        assert.equal(again.stats.loaded,3);
        assert.equal(again.get(url,'font'),undefined);
        assert.equal(fresh('new-source').stats.loaded,0);
        assert.equal(fresh('run','http://elsewhere').stats.loaded,0);
        const next=assetCache(origin);
        next.useSnapshot(again);
        await next.serve(route,'other');
        assert.equal(body,'js-2');
        await next.serve(route);
        assert.equal(body,'js-1');
        assert.equal(fetched,2);
        assert.equal(again.stats.hits,1);
        fs.writeFileSync(file,'incomplete');
        const broken=fresh();
        assert.equal(broken.stats.loaded,0);
        assert.equal(broken.stats.invalid,true);
      })().catch(e=>{console.error(e);process.exitCode=1;});
    """, tmp_path],cwd=skill_root,check=True)
