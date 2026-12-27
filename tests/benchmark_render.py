"""Run manually with Playwright and Chromium installed. No external service required."""
import argparse
import json
import sys
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

TOOLS = Path(__file__).resolve().parents[1] / "tools"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.project_temp import configure_temp

configure_temp()

BUTTONS = '<button @click="search">Search</button><button disabled @click="add">Add</button><button id="edit" @click="edit">Edit</button>'
HTML = """<meta charset="utf-8"><main data-u="U1">Loading</main>""" + BUTTONS + """
<script>
fetch('/api' + location.pathname).then(r => r.json()).then(data => {
  document.querySelector('main').textContent = data.map(row => row.name).join(' ');
  document.querySelector('#edit').onclick = () => {
    document.body.setAttribute('aria-busy', 'true');
    setTimeout(() => {
      const dialog = document.createElement('div');
      dialog.setAttribute('role', 'dialog');
      dialog.setAttribute('data-u', 'U2');
      dialog.textContent = data[0].note;
      document.body.append(dialog);
      document.body.removeAttribute('aria-busy');
    }, 480);
  };
});
</script>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        api = self.path.startswith('/api')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json' if api else 'text/html')
        self.end_headers()
        rows = [dict(name=f"Row{i}", note=f"Note{i}") for i in range(1, 5)]
        html = HTML
        if getattr(self.server, 'vue', None):
            buttons = self.server.vue.read_text().split('<template>')[1].split('</template>')[0]
            html = HTML.replace('<main data-u="U1">Loading</main>' + BUTTONS, buttons)
        self.wfile.write((json.dumps(rows) if api else html).encode())


def read(file):
    return json.loads(file.read_text())


def compare(root, port):
    def write(name, data):
        path = root / name
        path.write_text(json.dumps(data))
        return path

    def node(tool, *args):
        subprocess.run(['node', TOOLS / tool, '--config', cfg, *args], check=True, timeout=120)

    pages = ['/a', '/b']
    base = f'http://127.0.0.1:{port}'
    cfg = write('cfg.json', dict(base=base, pages=pages,
                login=dict(url=base + '/login', steps=[dict(storage=dict(user='local'))], wait=50)))
    inv = write('inventory.json', dict(units=[dict(id='U1'), dict(id='U2')]))
    (root / 'View.vue').write_text('<template><div>' + BUTTONS + '</div></template>')
    graph = write('graph.json', dict(pages={'/a': dict(components=['View.vue'], endpoints={})}))
    click = dict(id='edit', actions=[dict(click='#edit')], expect=dict(textContains='Note1'), target='U2')
    check = dict(id='four', actions=[dict(wait=80)], expect=dict(textContains='Row4'))
    batches = [dict.fromkeys(pages, [check]), {'/a': [click, check], '/b': []}]
    outputs = []
    for mode in ['legacy', 'fast']:
        start = time.monotonic()
        fast = ['--fast'] if mode == 'fast' else []
        opens = 0
        results = []
        for index, batch in enumerate(batches):
            out = root / mode / str(index)
            node('explore.js', '--inventory', inv, '--out', out, '--jobs', '2', '--no-checklist',
                 '--candidates', write('batch.json', batch), '--cache-dir', root / 'cache', *fast)
            perf = read(out / 'performance.json')
            opens += perf['opens']
            if fast:
                assert perf['peak'] <= 2
                if index:
                    assert perf['skipped'] == ['/b'] and perf['reused'] == ['/a'] and perf['opens'] == 2
                    assert (out / 'a/baseline.html').read_bytes() == (out.parent / '0/a/baseline.html').read_bytes()
            for page in read(out / 'report.json'):
                if not page['candidates']:
                    continue
                assert page['stable'] and not page['invalid']
                for c in page['candidates']:
                    assert c['expect']['ok'] and not c['actionErrors'], c
                    if c['id'] == 'ext:edit':
                        assert c['targetReached']
                results.append((page['route'], page['baselineUnits'], page['candidates'],
                                [(s['id'], s['hash']) for s in page['states']]))
        render = time.monotonic() - start
        probe = root / 'probe.json'
        node('click-probe.js', '--graph', graph, '--root', root, '--run', out.parent / '0', '--out', probe, *fast)
        info = read(probe)['pages']['/a']
        fields = [f['field'] for c in info['clicks'] for f in c['newFields']]
        assert fields and info['healthy']
        if fast:
            assert [c['label'] for c in info['clicks']] == ['Edit']
        outputs.append((results, fields))
        print(mode, dict(opens=opens, render=round(render, 2), total=round(time.monotonic() - start, 2),
                         probeClicks=len(info['clicks'])), flush=True)
    assert outputs[0] == outputs[1], outputs


def pipeline(root, server):
    server.vue = root / 'src/View.vue'
    server.vue.parent.mkdir()
    server.vue.write_text('<template><div><main v-if="rows">Loading</main>' + BUTTONS + '</div></template>')
    cfg = root / 'project.json'
    cfg.write_text(json.dumps(dict(root='.', pages={'/a': 'src/View.vue'},
                                   base=f'http://127.0.0.1:{server.server_port}')))
    out = root / 'out'
    subprocess.run([sys.executable, TOOLS.parent / 'main.py', 'run', '--config', cfg, '--out', out,
                    '--skip-llm', '--jobs', '2', '--max-fields', '1', '--click-depth', '1',
                    '--max-clicks', '1', '--reload-wait', '0'], check=True, timeout=150)
    assert read(out / 'summary.json')['contentBlocks'][0]['shown'] > 0
    assert any(read(p)['reused'] for p in (out / '5-render').glob('*/performance.json'))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--pipeline', action='store_true')
    ap.add_argument('--repeat', type=int, default=1)
    args = ap.parse_args()
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        if args.pipeline:
            with tempfile.TemporaryDirectory() as tmp:
                pipeline(Path(tmp), server)
                server.vue = None
        for _ in range(args.repeat):
            with tempfile.TemporaryDirectory() as tmp:
                compare(Path(tmp), server.server_port)
