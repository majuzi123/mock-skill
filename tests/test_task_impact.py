import subprocess


def test_interruption_requires_normal_control_and_distinct_error(skill_root):
    subprocess.run(['node', '-e', r"""
      const assert = require('node:assert/strict');
      const {check} = require('./tools/relations');
      const key='GET /current', start='https://local/#/tasks';
      const baseline={id:'baseline',from:['baseline'],text:'tasks',checks:{textLen:400}};
      const cand={id:'http500 GET /current',source:'checklist',mutation:'http500',key};
      const state={id:'c01',from:[cand.id],text:'登 录',checks:{textLen:4},finalUrl:'https://local/#/login?redirect=/tasks'};
      function run(changes={},page={},candidate={}) {
        return check({stable:true, finalUrl:start, seeds:[{key,status:200}], candidates:[{...cand,...candidate}],
          states:[baseline,{...state,...changes}], ...page}).filter(f=>f.relation.startsWith('server-error'));
      }
      assert.equal(run()[0].relation,'server-error-to-login');
      assert.equal(run({text:'Sign in',finalUrl:'https://local/sign-in'})[0].relation,'server-error-to-login');
      assert.equal(run({text:'404 页面不存在',finalUrl:start})[0].relation,'server-error-to-not-found');
      for(const changes of [{text:'404 页面不存在，无访问权限'},{text:'sign out'}, {text:'登录已过期'},
                             {finalUrl:start+'?next=/login'}, {finalUrl:'https://local/#/login-help'}])
        assert.deepEqual(run(changes),[]);
      for(const page of [{stable:false},{seeds:[]},{seeds:[{key,status:401}]},{finalUrl:state.finalUrl}])
        assert.deepEqual(run({},page),[]);
      for(const c of [{mutation:'http403'},{hasActions:true},{source:'llm'},{actionErrors:['failed']}])
        assert.deepEqual(run({},{},c),[]);
    """], cwd=skill_root, check=True)


def test_row_loss_and_loading_need_direct_evidence(skill_root):
    subprocess.run(['node','-e',r"""
      const assert = require('node:assert/strict');
      const {check} = require('./tools/relations');
      const key='GET /rows', start='https://local/list';
      const base={id:'baseline',from:[],checks:{textLen:400,busy:false,tableRows:4}};
      const c={id:'null first name',key,kind:'shape-null',source:'shape',mutation:'body'};
      const error={check:'script-error'};
      const current={id:'s1',from:[c.id],finalUrl:start,checks:{busy:false,tableRows:0},problems:[error]};
      const run=(s={},over={},b=base)=>check({stable:true,finalUrl:start,seeds:[{key,status:200}],
          states:[b,{...current,...s}],candidates:[{...c,...over}]});
      assert.equal(run()[0].relation,'script-error-lost-table');
      assert.deepEqual(run({problems:[]}),[]);
      assert.deepEqual(run({from:['other',c.id]}),[]);
      assert.deepEqual(run({checks:{tableRows:1}}),[]);
      assert.deepEqual(run({finalUrl:'https://local/other'}),[]);
      assert.deepEqual(run({},{hasActions:true}),[]);
      assert.deepEqual(run({},{},{...base,checks:{textLen:20,tableRows:1}}),[]);
      assert.equal(run({checks:{busy:true,tableRows:4}})[0].relation,'script-error-with-loading');
      const failed={source:'checklist',mutation:'http500',loadingAfterResponseMs:2000};
      const found=run({checks:{busy:true,tableRows:0},problems:[]},failed);
      assert.equal(found.length,1);
      assert.equal(found[0].relation,'failed-list-still-loading');
      assert.deepEqual(run({checks:{busy:true,tableRows:0}},{...failed,mutation:'timeout',timedOutAfter:null}),[]);
    """],cwd=skill_root,check=True)


def test_count_visible_rows_excludes_empty_placeholder(skill_root):
    subprocess.run(['node','-e',r"""
      const { chromium }=require('playwright-core');
      const { checksInPage }=require('./tools/page-checks');
      const assert=require('node:assert/strict');
      (async()=>{
        const browser=await chromium.launch({channel:process.env.PW_CHANNEL||'chromium'});
        try {
          const page=await browser.newPage();
          await page.setContent('<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody>'+
          '<tr><td>One</td><td>value</td></tr><tr><td>Two</td><td>value</td></tr>'+
          '<tr hidden><td>hidden</td><td>value</td></tr><tr><td colspan="2">empty</td></tr></tbody></table>');
          assert.equal((await page.evaluate(checksInPage)).tableRows,2);
          await page.setContent('<table><tr><td colspan="2">empty</td></tr></table>');
          assert.equal((await page.evaluate(checksInPage)).tableRows,0);
        } finally {await browser.close();}
      })().catch(e=>{console.error(e);process.exitCode=1});
    """],cwd=skill_root,check=True)


def test_review_contains_only_its_own_failure_and_elapsed_time(skill_root):
    subprocess.run(['node','-e',r"""
      const assert = require('node:assert/strict');
      const {forState} = require('./tools/task-impact');
      const finding = {relation:'failure-looks-like-loading',note:'matches pending',state:'s1',
        candidates:['timeout'],loadingObservation:'loading visible',observations:[
          {candidate:'timeout',state:'s1'}, {candidate:'http500',state:'s2',loadingAfterResponseMs:2000}]};
      assert.deepEqual(forState([finding],'s1'),['failure-looks-like-loading: matches pending (timeout)']);
      const notes=forState([finding],'s2');
      assert.equal(notes[0],'failed-list-still-loading: loading visible (http500)');
      assert.ok(notes[1].includes('2000') && !notes.join('').includes('timeout'));
      assert.deepEqual(forState([finding],'s3'),[]);
      assert.deepEqual(forState([{relation:'original',state:'s1',note:'message',candidates:['x']}],'s1'),
        ['original: message (x)']);
    """],cwd=skill_root,check=True)


def test_server_error_and_identical_denial_share_one_group(skill_root):
    subprocess.run(['node','-e',r"""
      const assert=require('node:assert/strict');
      const {check}=require('./tools/relations');
      const key='GET /info';
      const candidates=['http500','http403'].map(mutation=>({id:mutation,key,source:'checklist',mutation}));
      const rep={stable:true,finalUrl:'http://app/tasks',seeds:[{key,status:200}],candidates,
        states:[{id:'baseline',checks:{textLen:300},from:['baseline']},
          {id:'c1',checks:{textLen:20},finalUrl:'http://app/#/login',text:'Login',from:['http500','http403']}]};
      const hits=check(rep);
      assert.equal(hits.length,1);
      assert.equal(hits[0].relation,'server-error-to-login');
      assert.deepEqual(hits[0].candidates,['http500','http403']);
    """],cwd=skill_root,check=True)


def test_login_after_missing_data_enriches_only_its_own_technical_error(skill_root):
    subprocess.run(['node', '-e', r"""
      const assert = require('node:assert/strict');
      const {explainLoginReturn} = require('./tools/task-impact');
      const key='GET /bootstrap', detail='technical detail';
      const p={stable:true, finalUrl:'http://local/#/list', seeds:[{key,status:200}],
        candidates:[{id:'missing',key,source:'shape',kind:'shape-null',mutation:'body',
          outcome:'new:c1',requestActivity:{count:1,baselineCount:1}}],
        states:[{id:'baseline',checks:{textLen:90},from:['baseline']},
          {id:'c1',text:'Sign in',finalUrl:'http://local/#/signin',from:['missing'],
           messages:['assignment got null'],problems:[{check:'raw-value',detail,at:{text:'assignment got null'}}]}]};
      for (const edit of [
        r=>r.stable=false, r=>r.finalUrl='http://local/#/login',
        r=>r.seeds[0].status=403, r=>r.candidates[0].hasActions=true,
        r=>r.candidates[0].requestActivity.count=0, r=>r.candidates[0].kind='shape-long',
        r=>r.states[1].messages=['unrelated'],r=>r.states[1].messages.push('Session expired'),
        r=>r.states[1].text='Overview',r=>r.states[1].from=['different','missing'],
        r=>r.candidates.push({...r.candidates[0]})
      ]) {
        const copy=structuredClone(p);edit(copy);
        const old=structuredClone(copy);explainLoginReturn(copy);assert.deepEqual(copy,old);
      }
      for(const variant of [{source:'shape',kind:'shape-null'},{source:'checklist',kind:'empty'}]){
        const copy=structuredClone(p);Object.assign(copy.candidates[0],variant);
        explainLoginReturn(copy);
        assert.equal(copy.states[1].problems.length,1);
        const issue=copy.states[1].problems[0];
        assert.equal(issue.check,'raw-value');
        assert.ok(issue.detail.startsWith(detail) && issue.detail.includes('登录'));
        const first=structuredClone(copy);explainLoginReturn(copy);assert.deepEqual(copy,first);
      }
    """], cwd=skill_root, check=True)
