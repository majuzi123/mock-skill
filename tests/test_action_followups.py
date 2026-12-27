import subprocess


def test_prioritize_later_requests_and_diversify_before_budget(skill_root):
    subprocess.run(['node','-e',r"""
        const assert = require('node:assert/strict');
        const {remember,choose,select}=require('./tools/action-followups');
        const events=[];
        remember(events,'GET /one',true,1);
        remember(events,'GET /two',true,1);
        remember(events,'GET /two',true,1);
        remember(events,'GET /one',true,2);
        remember(events,'POST /save',false,2);
        assert.equal(events.length,4);
        assert.deepEqual(choose(events,2),[events[3],events[0],events[1]]);
        assert.deepEqual(choose(events.slice(0,3),2),[events[2],events[1]]);
        const trial=(endpoint, step, name)=>({mutate:{
            followup:{key:endpoint,step},actions:[{click:'load'},{click:name}]
        }});
        const a=trial('GET /read',1,'confirm');
        const b=trial('POST /save',2,'save');
        const c=trial('POST /save',2,'create');
        assert.deepEqual(select([a,b,b,c],2),[b,c]);
        assert.deepEqual(select([a,b,b,c],3),[a,b,c]);
        const empty={mutate:{...a.mutate,kind:'body'}};
        assert.deepEqual(select([b,b,a,empty],3),[b,a,empty]);
        assert.equal(select([a,b],0).length,0);
    """],check=True,cwd=skill_root)


def test_review_reports_observed_step_and_does_not_claim_a_missed_fault(skill_root, tmp_path):
    import json
    source=tmp_path/'clicks2'/'users'
    source.mkdir(parents=True)
    report=dict(route='/users',states=[dict(id='baseline',**{'from':[]})],candidates=[])
    for i,observed in enumerate([True,False,None,True],1):
        tid=f'click:click "Edit {i}" > "Save" then http500 PUT /save'
        candidate=dict(kind='click-then',id=tid)
        if observed is not None:
            candidate['followup']=dict(key='PUT /save' if i!=4 else 'PUT /other',step=2,applied=observed)
        report['candidates'].append(candidate)
        report['states'].append(dict(id=f'c0{i}',**{'from':[tid]}))
    for state in report['states']:
        (source/(state['id']+'.png')).write_bytes(b'fixture')
    (source/'report.json').write_text(json.dumps(report))
    out=tmp_path/'review'
    subprocess.run(['node','tools/states-to-review.js','--runs',source.parent,'--out',out],
                   cwd=skill_root,check=True)
    packets=out/'preview/run/transition-packets'
    rows=[json.loads(p.read_text()) for p in sorted(packets.glob('*.json'))]
    assert len(rows)==5
    for i,p in enumerate(rows[1:],1):
        c=p['cause']
        assert c['actions']==[f'click path "Edit {i}" > "Save"']
        assert c['endpoint']==('PUT /other' if i==4 else 'PUT /save')
        assert 'undefined' not in c['summary']
        if i==3:
            assert 'requestAtAction' not in c['observedDifference']
            assert 'configured' in c['summary']
        else:
            assert c['observedDifference']['requestAtAction']==dict(step=2,applied=i==1)
            assert ('fails with HTTP 500' in c['summary'])==(i==1)
            assert ('not verified' in c['summary'])==(i!=1)
