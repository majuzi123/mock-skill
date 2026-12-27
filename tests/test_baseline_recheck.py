import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def test_repeat_fingerprint_includes_all_responses(skill_root):
    subprocess.run(['node','-e',"""
    const assert = require('node:assert/strict');
    const {recording} = require('./tools/baseline-recheck');
    const run = ({order = ['a','b'], text = '1', origin = 'http://local', query = '?x=1', pending = false,
                  errors = [], title = 'list'} = {}) => {
      const r = recording(() => true);
      for (const k of order) {
        const req = {url:()=>origin+'/'+k+query};
        r.start(req);
        if (!pending) r.response(req, {key:k,status:503,contentType:'application/json',text});
      }
      return r.fingerprint({fp:{tree:'list',fullText:title}, png:true, errors, finalUrl:'/'});
    };
    assert.ok(run());
    assert.equal(run(),run({order:['b','a']}));
    assert.equal(run(),run({query:'?x=2'}));
    for (const diff of [{order:['a','b','b']},{origin:'http://elsewhere'},{text:'0'},{title:'err'}])
      assert.notEqual(run(), run(diff));
    assert.equal(run({pending:true}),null);
    assert.equal(run({errors:['err']}),null);
    """],cwd=skill_root,check=True)


def test_live_recheck_abandons_changed_and_recovered_responses(skill_root, tmp_path):
    seen = []
    reply = [503, b'{"message":"failure"}']
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split('?')[0] == '/status':
                seen.append(reply[0])
                self.send_response(reply[0])
                self.send_header("Content-Type", "application/json")
                data = reply[1]
            else:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                data = b'<p id="p">normal</p><script>fetch("/status?nonce="+Math.random()).then(r=>r.json()).then(x=>p.textContent=x.message)</script>'
            self.end_headers()
            self.wfile.write(data)
        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            config = tmp_path / 'config.json'
            config.write_text(json.dumps(dict(base=f'http://127.0.0.1:{http.server_port}')))
            for i, (status, body, reuse) in enumerate([(503, 'failure', False), (503, 'failure', True),
                                                        (503, 'changed', False), (200, 'ok', False)]):
                reply[:] = [status, json.dumps({'message':body}).encode()]
                out = tmp_path / str(i)
                subprocess.run(['node','tools/explore.js','--config',config,'--out',out,'--pages','/',
                    '--fast','--no-freeze','--cache-dir',tmp_path/'cache','--recheck-baseline',
                    '--no-checklist'], cwd=skill_root, check=True, capture_output=True)
                metrics = json.loads((out/'performance.json').read_text())
                assert metrics.get('revalidated',[]) == (['/'] if reuse else [])
                assert metrics['opens'] == (1 if reuse else 3)
                page = json.loads((out/'report.json').read_text())[0]
                assert page['seeds'][0]['status'] == status and body in page['states'][0]['text']
            assert seen == [503, 503, 503, 200]
        finally:
            http.shutdown()


def test_recheck_option_on_marked_runs_only(tmp_path, skill_root, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.syspath_prepend(str(skill_root))
    from main import Pipeline
    pipe = Pipeline.__new__(Pipeline)
    pipe.root = pipe.cache_root = pipe.inv = tmp_path
    pipe.args = SimpleNamespace(legacy=False, recheck_baseline=True)
    assert '--recheck-baseline' not in pipe.render_flags(False)
    assert '--recheck-baseline' in pipe.render_flags(True)
    pipe.args.recheck_baseline = False
    assert '--recheck-baseline' not in pipe.render_flags(True)
