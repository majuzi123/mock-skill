import subprocess


def test_switch_row_only_after_first_row_message_and_failed_confirmation(skill_root):
    subprocess.run(['node','-e',r"""
      const assert = require('node:assert/strict');
      const { ingest, nextLevel } = require('./tools/block-graph');
      function plan({enable=true, stable=true, select=false, hasMessage=true, written=false,
                     errorIndex=-1, limit=10, depth=3, secondLevel=false}={}) {
        const b={id:'b1', label:'Run', file:'view.vue', line:1,
          action:{click:'[data-uxb~="b1"]',or:'text=Run'}, predicted:['m']};
        const v={select,steps:['confirm:ok'],respond:[{endpoint:'POST /items',status:200}],change:null,fallback:[]};
        const p={id:'p1',cid:'Confirm',button:b.id,keys:[...(select?['select-row']:[]),b.id,'confirm:ok'],
          level:secondLevel?2:1,actions:[...(select?[{click:'checkbox'}]:[]),b.action,{click:'ok'}],
          variant:JSON.stringify(v),status:'pending'};
        const page={paths:{p1:p}, level:p.level, selectable:[b.file], units:['m'],
          kinds:{m:'message'}, buttons:[b], reach:{}, baseline:[]};
        const err=JSON.stringify(p.actions.at(errorIndex))+': TimeoutError: locator.click: Timeout';
        ingest(page,{stable,candidates:[{id:p.cid,units:hasMessage?['m']:[],actionErrors:[err],
          mockedWrites:written?['POST /items']:[]}]},enable);
        return nextLevel(page,[],limit,depth,false,enable);
      }
      for(const select of [true,false]) {
        const paths=plan({select});
        assert.equal(paths.length,1);
        assert.match(paths[0].actions[0].click,/tr:nth-child\(2\)/);
        assert.ok(!paths[0].actions[0].or);
        assert.equal(paths[0].respond[0].endpoint,'POST /items');
        assert.match(paths[0].actions.at(-1).click,/message-box/);
        for(const options of [{enable:false},{stable:false},{hasMessage:false},{written:true},
                               {errorIndex:0},{limit:0},{depth:1},{secondLevel:true}]) {
          const result=plan({select,...options});
          assert.ok(!result.some(p=>p.actions.some(a=>a.click.includes('nth-child(2)'))));
        }
      }
    """],cwd=skill_root,check=True)


def test_different_entries_with_same_label_share_no_outcome(skill_root):
    subprocess.run(['node','-e',r"""
      const assert = require('node:assert/strict');
      const {nextLevel,ingest} = require('./tools/block-graph');
      const parents = ['left','right'].map((k,i)=>({
        id:'p'+(i+1), cid:'open '+k, level:1, keys:[k], labels:['New'], status:'ok',
        button:k, actions:[{click:'#'+k}], fresh:['dialog'], shown:['dialog']
      }));
      const page={paths:{p1:parents[0],p2:parents[1]},file:'one.vue',level:1,reach:{},
        baseline:[],units:['dialog','leftOnly','rightOnly'],kinds:{dialog:'overlay'},buttons:[
          {id:'save',label:'OK',file:'one.vue',line:10,action:{click:'#save'},inside:'dialog'}]};
      const paths=nextLevel(page,[],10,2,true);
      assert.equal(paths.length,2);
      assert.notEqual(paths[0].cid,paths[1].cid);
      assert.equal(parents[0].cid,'open left');
      assert.equal(parents[1].cid,'open right');
      ingest(page,{stable:true,candidates:[
        {id:'click:'+paths[1].cid,units:['rightOnly']},
        {id:'click:'+paths[0].cid,units:['leftOnly']}]});
      assert.deepEqual(paths[0].fresh,['leftOnly']);
      assert.deepEqual(paths[1].fresh,['rightOnly']);
    """],cwd=skill_root,check=True)
