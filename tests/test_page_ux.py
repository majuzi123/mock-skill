import subprocess


def test_visible_ux_signals_and_negative_controls(skill_root):
    subprocess.run(['node', '-e', r"""
    const assert = require('node:assert/strict');
    const {checksInPage,newProblems} = require('./tools/page-checks');
    const {chromium} = require('playwright-core');
    (async () => {
      const b = await chromium.launch({channel:process.env.PW_CHANNEL || 'chromium'});
      try {
        const p = await b.newPage();
        const html = '<input placeholder="输入密码" value="private123">' +
          '<section><span>管理员拥有全部权限</span><table><tr><td><input type=checkbox></td><td><input type=checkbox></td></tr></table></section>' +
          '<table style="table-layout:fixed;width:50px">' +
          '<tr><td style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">long.name@example.org</td></tr>'.repeat(2) +
          '</table>';
        await p.setContent(html);
        const cur = await p.evaluate(checksInPage);
        assert.deepEqual(cur.ux.map(x=>x.check),['password-visible','email-truncated','permission-selection']);
        assert(!JSON.stringify(cur.ux).includes('private123'));
        assert(!JSON.stringify(cur.ux).includes('example.org'));
        assert.equal(newProblems(cur,cur).length,0);
        await p.evaluate(()=>{
          document.querySelector('input').type='password';
          document.querySelector('[type=checkbox]').checked=true;
          document.querySelector('body > table').style.width='900px';
        });
        const base = await p.evaluate(checksInPage);
        assert.deepEqual(base.ux,[]);
        assert.equal(newProblems(base,cur).length,3);
        await p.setContent('<input style="display:none" placeholder="请输入密码"><input placeholder="password hint">');
        assert.deepEqual((await p.evaluate(checksInPage)).ux,[]);
      } finally { await b.close(); }
    })().catch(e=>{console.error(e);process.exitCode=1});
    """],cwd=skill_root,check=True)


def test_dialog_footer_and_visible_notification_evidence(skill_root):
    subprocess.run(['node', '-e', r"""
    const assert = require('node:assert/strict');
    const {checksInPage, newProblems} = require('./tools/page-checks');
    const {chromium} = require('playwright-core');
    (async () => {
      const b = await chromium.launch({channel:process.env.PW_CHANNEL || 'chromium'});
      try {
        const p = await b.newPage({viewport:{width:1000,height:600}});
        const dialog = '<div role="dialog"><div style="height:740px"></div><button>保 存</button></div>';
        const error = '<div role="alert" class="el-message"><span role="alert">验证失败 user-private</span></div>';
        const technical = '<div class="ant-message-notice">Request failed with status code 500</div>';
        await p.setContent(error.repeat(4) + technical + dialog);
        const current = await p.evaluate(checksInPage);
        assert.deepEqual(current.ux.map(f=>f.check), ['dialog-submit-below-fold','repeated-error-toast','raw-request-toast']);
        assert(!JSON.stringify(current.ux).includes('user-private'));
        await p.setContent(error.repeat(3) + '<div hidden>'+error+'</div>' +
          technical.replace('</div>', ' 请稍后重试</div>') + dialog.replace('740px','100px') +
          '<div style="height:700px"></div><button>保存</button>');
        const base = await p.evaluate(checksInPage);
        assert.deepEqual(base.ux,[]);
        assert.equal(newProblems(base,current).length,3);
        assert.equal(newProblems(current,current).length,0);
        await p.setContent(dialog.replace('保 存','取消') + error.repeat(5) + technical);
        assert.deepEqual((await p.evaluate(checksInPage)).ux,[]);
        await p.setContent(dialog.replace('保 存','保存权限'));
        assert.equal((await p.evaluate(checksInPage)).ux[0].check,'dialog-submit-below-fold');
        await p.setContent('<style>body{margin:0}button{height:40px}</style>' +
          dialog.replace('740px','599px').replace('保 存','Confirm'));
        assert.equal((await p.evaluate(checksInPage)).ux[0].check,'dialog-submit-below-fold');
        await p.setContent('<style>body{margin:0}button{height:40px}</style>' + dialog.replace('740px','570px'));
        assert.deepEqual((await p.evaluate(checksInPage)).ux,[]);
        await p.setContent(dialog.replace('<div style','<button>确定</button><div style'));
        assert.deepEqual((await p.evaluate(checksInPage)).ux,[]);
      } finally { await b.close(); }
    })().catch(e=>{console.error(e);process.exitCode=1});
    """], cwd=skill_root,check=True)


def test_empty_access_error_requires_visible_not_found_and_known_cause(skill_root):
    subprocess.run(['node', '-e', r"""
    const assert = require('node:assert/strict');
    const {check} = require('./tools/relations');
    function run(key,text,baseline='normal') {
      const id='empty GET '+key;
      return check({states:[{id:'baseline',text:baseline,from:['baseline']},{id:'c01',text,from:[id]}],
        candidates:[{id,mutation:'body',source:'checklist',key:'GET '+key.split(' ')[0]}]});
    }
    const msg='404 抱歉，访问的页面不存在';
    for (const key of ['/menus/routes data','/get-async-routes data','/users/me data.permissions']) {
      assert.equal(run(key,msg)[0].relation,'empty-access-not-found');
      assert.deepEqual(run(key,'404'),[]);
      assert.deepEqual(run(key,msg+' 权限不足'),[]);
      assert.deepEqual(run(key,msg,msg),[]);
    }
    assert.deepEqual(run('/products data',msg),[]);
    """],cwd=skill_root,check=True)


def test_password_column_masks_and_column_alignment(skill_root):
    import subprocess
    subprocess.run(['node','-e',"""
    const assert = require('node:assert/strict');
    const {chromium} = require('playwright-core');
    const {checksInPage} = require('./tools/page-checks');
    (async () => {
      const browser = await chromium.launch({channel:process.env.PW_CHANNEL || 'chromium'});
      try {
        const page = await browser.newPage();
        for (const [header,value,want] of [
          ['密码','<span>fake-123</span>',1],['password','******',0],['密码','••••••',0],
          ['密码','<span style="-webkit-text-security:disc">fake-123</span>',0],
          ['密码','<button>修改密码</button>',0],['密码强度','普通级别',0],
          ['密码','<span hidden>fake-123</span>',0]]) {
          await page.setContent('<table><thead><tr><th>Name</th><th>'+header+'</th></tr></thead><tbody><tr><td>person</td><td>'+value+'</td></tr></tbody></table>');
          const rows = (await page.evaluate(checksInPage)).ux.filter(r=>r.check==='password-column-visible');
          assert.equal(rows.length,want);
          assert.ok(!JSON.stringify(rows).includes('fake-123'));
        }
      } finally {await browser.close();}
    })().catch(e=>{console.error(e);process.exitCode=1});
    """],check=True,cwd=skill_root)


def test_pagination_zero_while_pending_with_different_images(skill_root):
    subprocess.run(['node','-e',r"""
    const assert = require('node:assert/strict');
    const {checksInPage} = require('./tools/page-checks');
    const {check} = require('./tools/relations');
    const {chromium} = require('playwright-core');
    (async()=>{
      const b=await chromium.launch({channel:process.env.PW_CHANNEL || 'chromium'});
      try {
        const p=await b.newPage();
        const total=async html=>{
          await p.setContent(html);
          return (await p.evaluate(checksInPage)).paginationTotal;
        };
        const badge=n=>'<span class="el-pagination__total">共 '+n+' 条</span>';
        assert.equal(await total(badge(0)),0);
        assert.equal(await total(badge(22)),22);
        assert.equal(await total(badge(0)+badge(2)),null);
        assert.equal(await total('<div hidden>'+badge(0)+'</div>'),null);
        assert.equal(await total(badge('20+')),null);
        const key='GET /items', url='https://local/items';
        const state=(id,n)=>({id,from:[id],hash:'same',treeHash:'tree',finalUrl:url,
          checks:{paginationTotal:n,busy:false,textLen:100,tableRows:0}});
        const normal=state('baseline',20), held=state('waiting',0), none=state('empty',0);
        normal.hash='normal';
        const candidate=(id,mutation)=>({id,source:'checklist',mutation,key,outcome:'new:'+id});
        const a=candidate('waiting','pending'), e={...candidate('empty','body'),kind:'empty'};
        const rep={stable:true,states:[normal,held,none],candidates:[a,e],seeds:[{key,status:200}]};
        const hits=()=>check(rep).filter(f=>f.relation==='loading-looks-like-empty');
        assert.equal(hits().length,1);
        assert.equal(hits()[0].state,'waiting');
        assert.equal(hits()[0].comparedState,'empty');
        for(const [o,k,v] of [[rep,'stable',false],[held.checks,'busy',true],[none,'hash','different'],
            [held,'messages',['正在加载']],[held,'finalUrl','https://local/login'],[a,'hasActions',true],
            [e,'actionErrors',['failed']],[normal.checks,'paginationTotal',0],[none.checks,'paginationTotal',null]]) {
          const old=o[k];o[k]=v;assert.equal(hits().length,0,k);o[k]=old;
        }
      } finally { await b.close(); }
    })().catch(e=>{console.error(e);process.exitCode=1});
    """],cwd=skill_root,check=True)
