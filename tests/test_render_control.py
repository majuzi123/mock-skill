"""Browser-independent checks for run scheduling and field probes."""
import json
import subprocess


def test_global_limit_order_and_probe_filter(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {queue, probeEntry} = require('./tools/render-control');
      (async () => {
        const q = queue(2);
        const tasks = [35, 10, 5, 5].map((ms, i) => q.run(async () => {
          await new Promise(resolve => setTimeout(resolve, ms));
          return i;
        }));
        assert.deepEqual(await Promise.all(tasks), [0, 1, 2, 3]);
        assert.deepEqual(q.stats, {opens: 4, peak: 2});
        const single = queue(1);
        await assert.rejects(single.run(() => { throw Error('test'); }));
        assert.equal(await single.run(() => 42), 42);
        const order = [], scheduled = queue(1);
        await Promise.all([scheduled.run(() => order.push('busy')), scheduled.run(() => order.push('path')),
                           scheduled.run(() => order.push('setup'), true)]);
        assert.deepEqual(order, ['busy', 'setup', 'path']);
        assert.equal(probeEntry({label: '取 消'}), false);
        assert.equal(probeEntry({label: '删除', handler: 'showDetails'}), true);
        assert.equal(probeEntry({label: '分配角色'}), true);
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], cwd=skill_root, check=True)


def test_empty_batch_never_launches_browser(skill_root, tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(dict(pages=["/one"], base="http://invalid")))
    candidates = tmp_path / "empty.json"
    candidates.write_text("{}")
    stale = tmp_path / "one/report.json"
    stale.parent.mkdir()
    stale.write_text("[]")
    subprocess.run(["node", "tools/explore.js", "--fast", "--config", cfg,
                    "--candidates", candidates, "--no-checklist", "--out", tmp_path],
                   cwd=skill_root, check=True)
    assert not stale.exists()
    assert json.loads((tmp_path / "report.json").read_text()) == []
    stats = json.loads((tmp_path / "performance.json").read_text())
    assert stats["opens"] == 0 and stats["skipped"] == ["/one"]


def test_driver_cache_scope_and_modes(tmp_path, monkeypatch, skill_root):
    from types import SimpleNamespace
    monkeypatch.syspath_prepend(str(skill_root))
    from main import Pipeline

    vue = tmp_path / 'src/Page.vue'
    vue.parent.mkdir()
    vue.write_text('<template>Hello</template>')
    config = tmp_path / "config.json"
    config.write_text(json.dumps(dict(root=".", pages={"/": "src/Page.vue"}, base="http://localhost")))
    args = SimpleNamespace(config=config, out=tmp_path / "out", jobs=3, node_modules=None, legacy=False,
                           review_batch_size=3, review_all_rules=False)
    pipeline = Pipeline(args)
    pipeline.cache_root = tmp_path / 'session'
    captured = []

    def fake_node(step, tool, *argv):
        captured.append(argv)
        out = argv[argv.index("--out") + 1]
        out.mkdir(exist_ok=True)
        (out / "report.json").write_text("[]")

    pipeline.node = fake_node
    pipeline.explore("record", "record", None, marked=False)
    assert "--cache-dir" not in captured[-1]

    def scope():
        pipeline.explore("render-checklist", "endpoints", None)
        argv = captured[-1]
        assert "--fast" in argv
        return argv[argv.index("--cache-dir") + 1]

    before = scope()
    assert before == scope()
    vue.write_text('<template>Hello there</template>')
    assert before != scope()
    assert "submit-batch" in pipeline.review_prompt() and "--size 3" in pipeline.review_prompt()
    args.legacy = True
    pipeline.explore("render-checklist", "endpoints", None)
    assert "--fast" not in captured[-1] and "--cache-dir" not in captured[-1]
    assert "submit-batch" not in pipeline.review_prompt()


def test_retries_after_an_injected_failure_are_learned_per_endpoint(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {retryWatch} = require('./tools/render-control');
      let t = 0;
      const watch = retryWatch(() => t);
      // first failure of an endpoint: the fixed wait applies, counted from the failure
      const a = watch.open('GET /list');
      assert.equal(a.remaining(1200), 0);
      a.request(); a.failed();
      t = 400; assert.equal(a.remaining(1200), 800);
      // the project sends it again after one second: wait for the retries to stop
      t = 1000; a.request(); assert.equal(a.remaining(1200), 50); a.failed();
      t = 2000; a.request(); a.failed();
      t = 2500; assert.equal(a.remaining(1200), 1300);
      t = 3800; assert.equal(a.remaining(1200), 0);
      assert.deepEqual([...watch.learned], [['GET /list', {gap: 1000, count: 2}]]);
      // the next failure of that endpoint waits for a retry even before one is seen ...
      t = 10000; const b = watch.open('GET /list'); b.request(); b.failed();
      t = 10100; assert.equal(b.remaining(1200), 1700);
      // ... and stops soon after the last known retry, while its message is still on the page
      t = 11000; b.request(); b.failed(); t = 12000; b.request(); b.failed();
      t = 12100; assert.equal(b.remaining(1200), 300);
      t = 12400; assert.equal(b.remaining(1200), 0);
      // an endpoint that was not retried: fixed wait once, none afterwards
      const c = watch.open('GET /other'); c.request(); c.failed();
      t = 13600; assert.equal(c.remaining(1200), 0);
      const d = watch.open('GET /other'); d.request(); d.failed();
      assert.equal(d.remaining(1200), 0);
      assert.equal(watch.learned.get('GET /other').gap, 0);
    """], cwd=skill_root, check=True)


def test_content_that_changes_on_its_own_is_found_and_left_out(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {chromium} = require('playwright-core');
      const {fingerprintInPage, selfChangingInPage} = require('./tools/explore');
      (async () => {
        const browser = await chromium.launch({channel: process.env.PW_CHANNEL || 'chrome'});
        try {
          const page = await browser.newPage();
          // Pause before installing the carousel interval. A busy host can otherwise
          // sample after four ticks instead of three and miss the class change.
          const start = Date.UTC(2025, 0, 1);
          await page.clock.install({time: start});
          await page.clock.pauseAt(start + 60000);
          // u2: a clock (its text changes); u5: a carousel (only the class of the current item moves); u4: an svg has no innerText
          await page.setContent(`<div data-u="u1"><p data-u="u2" id="ad">first</p><table data-u="u3"><tr><td>row</td></tr></table>
            <svg data-u="u4" width="9" height="9"><rect width="9" height="9"/></svg>
            <ul data-u="u5"><li class="on">one</li><li>two</li></ul></div>
            <script>let n = 0; const t = setInterval(() => { document.getElementById('ad').textContent = 'ad ' + (n += 1);
              for (const li of document.querySelectorAll('li')) li.classList.toggle('on'); }, 100);</script>`);
          await page.evaluate(selfChangingInPage, true);
          const vol = {out: ['u2'], look: ['u5']};
          const before = await page.evaluate(fingerprintInPage, vol);
          const plain = await page.evaluate(fingerprintInPage, null);
          await page.clock.runFor(350);
          await page.evaluate(selfChangingInPage, false);
          // a change that has gone back to where it started still counts
          await page.evaluate(() => { clearInterval(t); document.getElementById('ad').textContent = 'first';
            document.querySelectorAll('li')[0].className = 'on'; document.querySelectorAll('li')[1].className = ''; });
          const found = await page.evaluate(selfChangingInPage, false);
          // the innermost marked units, not the page around them, each with what changes in it
          assert.deepEqual(found.map((x) => [x.units[0], x.changes, x.small]), [['u2', 'content', true], ['u5', 'look', true]]);
          await page.evaluate(() => { document.getElementById('ad').textContent = 'other'; for (const li of document.querySelectorAll('li')) li.classList.toggle('on'); });
          const after = await page.evaluate(fingerprintInPage, vol);
          assert.equal(after.tree, before.tree);
          assert.equal(after.fullText, before.fullText);
          assert.equal(after.fullText, 'row one two');
          const now = await page.evaluate(fingerprintInPage, null);
          assert.notEqual(now.fullText, plain.fullText);
          assert.notEqual(now.tree, plain.tree);
          // what a "look" unit shows still counts: an item that is gone is a different page
          await page.evaluate(() => document.querySelector('li').remove());
          const fewer = await page.evaluate(fingerprintInPage, vol);
          assert.notEqual(fewer.tree, before.tree);
          assert.notEqual(fewer.fullText, before.fullText);
        } finally {
          await browser.close();
        }
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], cwd=skill_root, check=True, timeout=60)


def test_application_files_are_downloaded_once_and_only_complete_answers_are_kept(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {assetCache} = require('./tools/render-control');
      (async () => {
        const cache = assetCache('http://x');
        const req = (url, type = 'script', method = 'GET') => ({url: () => url, resourceType: () => type, method: () => method});
        assert.equal(cache.cacheable(req('http://x/a.js')), true);
        assert.equal(cache.cacheable(req('http://x/api', 'xhr')), false);
        assert.equal(cache.cacheable(req('http://x/', 'document')), false);
        assert.equal(cache.cacheable(req('http://x/a.js', 'script', 'POST')), false);
        assert.equal(cache.cacheable(req('http://x/main.hot-update.js')), false);
        assert.equal(cache.cacheable(req('https://pictures.example/300/600?random=1', 'image')), false);
        let downloads = 0;
        const route = (url, status = 200) => {
          const r = {done: null, request: () => req(url),
            fetch: async () => { downloads += 1; return {status: () => status, headers: () => ({'content-type': 'text/javascript', 'Content-Encoding': 'gzip'}), body: async () => Buffer.from('x')}; },
            fulfill: async (o) => { r.done = o; }, fallback: async () => { r.done = 'server'; }};
          return r;
        };
        // two contexts ask for the same file at the same moment: one download, both answered, no encoding header left
        const [a, b] = [route('http://x/a.js'), route('http://x/a.js')];
        await Promise.all([cache.serve(a), cache.serve(b)]);
        assert.equal(downloads, 1);
        assert.deepEqual(a.done.headers, {'content-type': 'text/javascript'});
        assert.equal(b.done.body.toString(), 'x');
        assert.deepEqual(cache.stats, {fetched: 1, reused: 1});
        // an answer that is not complete is not kept: the server is asked again every time
        const c = route('http://x/missing.js', 404); await cache.serve(c);
        const d = route('http://x/missing.js', 404); await cache.serve(d);
        assert.equal(c.done, 'server'); assert.equal(d.done, 'server'); assert.equal(downloads, 3);
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], cwd=skill_root, check=True)


def test_a_field_the_page_never_mentions_is_not_changed(skill_root, tmp_path):
    page = tmp_path / "run/users"
    page.mkdir(parents=True)
    (page / "report.json").write_text(json.dumps({"route": "/users"}))
    body = {"data": [{"name": "a", "secret": "b", "label": "c"}]}
    (page / "seeds.json").write_text(json.dumps({"GET /api/users": {"status": 200, "body": body}, "GET /api/menu": {"status": 200, "body": body}}))
    mentions = {"data[].name": ["Users.vue"], "data[].secret": [], "data[].label": []}
    graph = {"pages": {"/users": {
        "endpoints": {"GET /api/users": {"owners": ["api.js"], "shell": False}, "GET /api/menu": {"owners": [], "shell": True}},
        "fieldMentions": {f"{key} {path}": files for key in ("GET /api/users", "GET /api/menu") for path, files in mentions.items()}}}}
    (tmp_path / "graph.json").write_text(json.dumps(graph))
    # the probe saw "label" on the page: a library component shows it under a built-in name
    probe = {"pages": {"/users": {"healthy": True, "markedFields": [], "visibleAtStart": ["GET /api/users data[].label"], "clicks": []}}}
    (tmp_path / "probe.json").write_text(json.dumps(probe))
    out = tmp_path / "fields.json"
    subprocess.run(["node", "tools/data-shapes.js", "--run", tmp_path / "run", "--out", out, "--probe", tmp_path / "probe.json",
                    "--graph", tmp_path / "graph.json"], cwd=skill_root, check=True)
    kept = {c["id"] for c in json.loads(out.read_text())["/users"]}
    skipped = json.loads((tmp_path / "fields.skipped.json").read_text())["/users"]
    assert {x["id"] for x in skipped} == {"null GET /api/users data.0.secret", "long GET /api/users data.0.secret"}
    assert all(x["why"].startswith("field not mentioned") for x in skipped)
    # kept: a mentioned field, a field the probe saw, and every field of a request the layout sends
    assert {"null GET /api/users data.0.name", "null GET /api/users data.0.label", "null GET /api/menu data.0.secret"} <= kept


def test_a_field_gets_the_other_values_the_code_compares_it_with(skill_root, tmp_path):
    page = tmp_path / "run/orders"
    page.mkdir(parents=True)
    (page / "report.json").write_text(json.dumps({"route": "/orders"}))
    body = {"code": 0, "data": [{"status": "approved", "kind": 1, "note": "x"}]}
    (page / "seeds.json").write_text(json.dumps({"GET /api/orders": {"status": 200, "body": body}}))
    src = tmp_path / "repo/src"
    src.mkdir(parents=True)
    (src / "Orders.vue").write_text("""<template>
  <el-tag v-if="row.status === 'rejected'">no</el-tag>
  <span v-else-if="['pending', 'approved'].includes(row.status)">{{ row.kind == 2 ? 'b' : 'a' }}</span>
</template>
<script setup lang="ts">
const row = defineProps<{ row: any }>().row
function label(r: any) { switch (r.kind) { case 3: return 'c'; default: return '' } }
</script>
""")
    (src / "request.ts").write_text("export function ok<T>(res: any) { return <T>res.data && res.code !== 0 && res.code === 401 }\n")
    key = "GET /api/orders"
    graph = {"pages": {"/orders": {"endpoints": {key: {"owners": ["src/Orders.vue"], "shell": False}}, "fieldMentions": {
        f"{key} code": ["src/request.ts"], f"{key} data[].status": ["src/Orders.vue"], f"{key} data[].kind": ["src/Orders.vue"],
        f"{key} data[].note": ["src/Orders.vue"]}}}}
    (tmp_path / "graph.json").write_text(json.dumps(graph))
    out = tmp_path / "fields.json"
    subprocess.run(["node", "tools/data-shapes.js", "--run", tmp_path / "run", "--out", out, "--graph", tmp_path / "graph.json",
                    "--root", tmp_path / "repo"], cwd=skill_root, check=True)
    got = {c["id"]: c["set"][0]["value"] for c in json.loads(out.read_text())["/orders"] if c["kind"] in ("shape-value", "shape-other")}
    # every literal the code names, except the one the recording already holds; then one value the code does not name
    assert {k: v for k, v in got.items() if k.startswith("value")} == {
        f'value {key} code = 401': 401,
        f'value {key} data.0.status = "rejected"': "rejected", f'value {key} data.0.status = "pending"': "pending",
        f'value {key} data.0.kind = 2': 2, f'value {key} data.0.kind = 3': 3}
    assert set(k for k in got if k.startswith("other")) == {f"other {key} code", f"other {key} data.0.status", f"other {key} data.0.kind"}
    assert got[f"other {key} code"] not in (0, 401) and got[f"other {key} data.0.status"] not in ("rejected", "pending", "approved")


def test_a_source_file_that_cannot_be_read_is_reported_not_taken_as_no_values(skill_root, tmp_path):
    page = tmp_path / "run/orders"
    page.mkdir(parents=True)
    (page / "report.json").write_text(json.dumps({"route": "/orders"}))
    (page / "seeds.json").write_text(json.dumps({"GET /api/orders": {"status": 200, "body": {"status": "a"}}}))
    graph = {"pages": {"/orders": {"endpoints": {"GET /api/orders": {"owners": ["gone.vue"], "shell": False}},
                                   "fieldMentions": {"GET /api/orders status": ["gone.vue"]}}}}
    (tmp_path / "graph.json").write_text(json.dumps(graph))
    (tmp_path / "repo").mkdir()
    out = tmp_path / "fields.json"
    subprocess.run(["node", "tools/data-shapes.js", "--run", tmp_path / "run", "--out", out, "--graph", tmp_path / "graph.json",
                    "--root", tmp_path / "repo"], cwd=skill_root, check=True)
    skipped = json.loads((tmp_path / "fields.skipped.json").read_text())["/orders"]
    assert [x for x in skipped if x["why"].startswith("a source file that mentions this field could not be read")]


def test_a_state_is_told_apart_by_the_messages_shown_not_by_the_ones_still_on_the_page(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {chromium} = require('playwright-core');
      const {fingerprintInPage} = require('./tools/explore');
      (async () => {
        const browser = await chromium.launch({channel: process.env.PW_CHANNEL || 'chrome'});
        const page = await browser.newPage();
        const body = '<table><tr><td>row</td></tr></table>';
        const at = async (html, ever) => { await page.setContent(body + html); await page.evaluate((e) => { window.__uxMsgs = e; }, ever); return page.evaluate(fingerprintInPage, null); };
        const toast = '<div class="el-message" style="position:fixed;top:20px;left:40px;width:200px;height:30px">request failed</div>';
        const shown = await at(toast, ['request failed']);
        // captured late: the message is fading out, or already gone
        const fading = await at(toast.replace('position:fixed', 'opacity:0;position:fixed'), ['request failed']);
        const gone = await at('', ['request failed']);
        const twice = await at(toast + toast, ['request failed', 'request failed']);
        for (const late of [fading, gone, twice]) {
          assert.equal(late.tree, shown.tree);
          assert.equal(late.fullText, shown.fullText);
        }
        assert.deepEqual(shown.messageBoxes, [{x0: 40, y0: 20, x1: 240, y1: 50}]);
        assert.deepEqual(gone.messageBoxes, []);
        // no message was ever shown, or another one: a different state
        const never = await at('', []);
        const other = await at('', ['saved']);
        assert.equal(never.fullText, 'row');
        assert.notEqual(never.fullText, shown.fullText);
        assert.notEqual(other.fullText, shown.fullText);
        // a dialog stays until it is answered, so it is part of the page as before
        const dialog = await at('<div class="el-message-box">delete?</div>', []);
        assert.notEqual(dialog.tree, never.tree);
        await browser.close();
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], cwd=skill_root, check=True)


def test_an_animation_that_never_ends_does_not_make_two_states_of_one_page(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {chromium} = require('playwright-core');
      const {fingerprintInPage} = require('./tools/explore');
      (async () => {
        const browser = await chromium.launch({channel: process.env.PW_CHANNEL || 'chrome'});
        const page = await browser.newPage();
        const css = '<style>@keyframes ping{75%,100%{transform:scale(2);opacity:0}} .dot{display:inline-block;width:8px;height:8px;opacity:.75}</style>';
        const dot = (extra) => css + '<p>row</p><span class="dot" style="' + extra + '"></span>';
        await page.setContent(dot('animation:ping 1s linear infinite'));
        const trees = new Set();
        for (let i = 0; i < 12; i += 1) { trees.add((await page.evaluate(fingerprintInPage, null)).tree); await page.waitForTimeout(90); }
        assert.equal(trees.size, 1);
        // read as at the start of the animation, and the animation goes on afterwards
        assert.match([...trees][0], /span\\.dot/);
        assert.equal(await page.evaluate(() => document.getAnimations()[0].playState), 'running');
        // an element that is transparent without any animation is still not part of the page
        await page.setContent(dot('opacity:0'));
        assert.doesNotMatch((await page.evaluate(fingerprintInPage, null)).tree, /span\\.dot/);
        await browser.close();
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], cwd=skill_root, check=True)


def test_time_in_the_page_moves_only_when_the_tool_moves_it(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {chromium} = require('playwright-core');
      const {network, observe, virtualClock, advance, settleVirtual} = require('./tools/render-control');
      (async () => {
        const browser = await chromium.launch({channel: process.env.PW_CHANNEL || 'chrome'});
        const context = await browser.newContext();
        const vt = await virtualClock(context, Date.now());
        const page = await context.newPage();
        await page.route('**/page', (r) => r.fulfill({contentType: 'text/html', body: `<p id=n>0</p><p id=x>waiting</p><script>
          setInterval(() => { n.textContent = Number(n.textContent) + 1; }, 2000);
          const r = new XMLHttpRequest(); r.open('GET', '/never'); r.timeout = 5000;
          r.ontimeout = () => { x.textContent = 'timed out'; }; r.send();
        </script>`}));
        await page.route('**/never', () => {});
        const idle = network(page, (rq) => !rq.url().endsWith('/never'));
        await observe(page);
        const started = Date.now();
        await page.goto('http://app.test/page');
        await settleVirtual(page, idle, {}, vt, {held: true});
        const read = () => page.evaluate(() => [n.textContent, x.textContent]);
        // however long the load took, the timer has not fired yet and the request has not run into its limit
        assert.deepEqual(await read(), ['0', 'waiting']);
        await advance(page, idle, vt, 4000);
        assert.deepEqual(await read(), [String(Math.floor(vt.now / 2000)), 'waiting']);
        assert.deepEqual(await page.evaluate(() => window.__uxLimits), [{key: 'GET /never', ms: 5000, fired: false}]);
        await advance(page, idle, vt, 5000 - vt.now + 500, 15000, 500);
        assert.deepEqual(await read(), ['2', 'timed out']);
        assert.equal((await page.evaluate(() => window.__uxLimits))[0].fired, true);
        // more than five seconds of the page in much less real time
        assert.ok(Date.now() - started < 5000);
        await browser.close();
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], cwd=skill_root, check=True)


def test_a_file_is_kept_per_account_and_a_personal_answer_is_not_kept(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {assetCache} = require('./tools/render-control');
      (async () => {
        const cache = assetCache('http://x');
        let downloads = 0;
        const route = (url, headers = {}) => {
          const r = {done: null, request: () => ({url: () => url, resourceType: () => 'script', method: () => 'GET'}),
            fetch: async () => { downloads += 1; const n = downloads; return {status: () => 200, headers: () => ({'content-type': 'text/javascript', ...headers}), body: async () => Buffer.from('answer ' + n)}; },
            fulfill: async (o) => { r.done = o; }, fallback: async () => { r.done = 'server'; }};
          return r;
        };
        // the same file asked for by two accounts is downloaded once for each, and each gets its own copy back
        const a = route('http://x/menu.js'); await cache.serve(a, 'admin');
        const b = route('http://x/menu.js'); await cache.serve(b, 'editor');
        const c = route('http://x/menu.js'); await cache.serve(c, 'editor');
        assert.equal(downloads, 2);
        assert.equal(a.done.body.toString(), 'answer 1');
        assert.equal(b.done.body.toString(), 'answer 2');
        assert.equal(c.done.body.toString(), 'answer 2');
        // an answer the server marks as belonging to one visitor is never kept, even for the same account
        for (const h of [{'set-cookie': 's=1'}, {'cache-control': 'private, max-age=60'}, {'cache-control': 'no-store'}, {vary: 'Cookie'}, {vary: 'Authorization'}]) {
          const before = downloads;
          const url = 'http://x/' + JSON.stringify(h).length + Object.keys(h)[0] + Object.values(h)[0].length + '.js';
          await cache.serve(route(url, h), 'admin');
          await cache.serve(route(url, h), 'admin');
          assert.equal(downloads, before + 2, JSON.stringify(h));
        }
      })().catch(e => { console.error(e); process.exitCode = 1; });
    """], cwd=skill_root, check=True)


def test_host_profile_has_exclusive_phases_and_overlapping_slots(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {profiler} = require('./tools/render-profile');
      const {EventEmitter} = require('node:events');
      let t = 10;
      const p = profiler(() => t);
      t = 15;
      p.ready();
      const a = p.begin('/a','c01','scenario', 12);
      const page = new EventEmitter(), req = {};
      a.observe(page, () => true);
      t = 17;
      a.action('click');
      page.emit('request',req);
      const b = p.begin('/b','c02','scenario', 16);
      t = 20;
      const prev = a.phase('networkBarrier');
      t = 24;
      page.emit('requestfinished',req);
      a.phase(prev);
      t = 28;
      a.finish(false);
      t = 31;
      b.finish(true);
      t = 37;
      b.phase('late');
      const r = p.report();
      assert.equal(r.startupMs,5);
      assert.equal(r.wallMs,27);
      assert.equal(r.slotMs,27);
      assert.equal(r.opens[0].queueMs,3);
      assert.equal(r.opens[0].api.elapsedMs,7);
      assert.deepEqual(r.phases,{setup:16,click:7,networkBarrier:4});
      assert.equal(r.opens[1].hung,true);
      assert.equal(JSON.stringify(r).includes('late'),false);
    """], cwd=skill_root, check=True)


def test_boot_clock_batches_only_quiet_frames(skill_root):
    subprocess.run(["node","-e", """
    const assert = require('node:assert/strict');
    const {settleVirtual} = require('./tools/render-control');
    async function run(opts, moving, cfg={bootClockStep:300}) {
      const vt={now:0}, ticks=[];
      const page={
        waitForTimeout:async()=>{},
        clock:{runFor:async ms=>ticks.push(ms)},
        evaluate:async()=>({ready:true, moving:moving && ticks.length===2, quiet:vt.now})
      };
      await settleVirtual(page,()=>true,cfg,vt,opts);
      return ticks;
    }
    (async()=>{
      assert.deepEqual(await run({boot:true},false,{}),[100,200,200,200]);
      assert.deepEqual(await run({boot:true}),[100,300,300]);
      assert.deepEqual(await run({boot:true},true),[100,300,100,300,300]);
      assert.deepEqual(await run({boot:true,held:true}),Array(7).fill(100));
      assert.deepEqual(await run({action:true}),Array(4).fill(100));
    })().catch(e=>{console.error(e); process.exitCode=1});
    """],cwd=skill_root,check=True)


def test_viewport_waits_for_first_baseline_api_within_existing_limit(skill_root):
    subprocess.run(["node", "-e", """
      const assert = require('node:assert/strict');
      const {settleVirtual} = require('./tools/render-control');
      async function ready(at) {
        const vt = {now:0,thrown:[]};
        const page = {clock:{runFor:async()=>{}},waitForTimeout:async()=>{},
                      evaluate:async()=>({moving:0,ready:true,quiet:9999})};
        await settleVirtual(page,()=>true,{settle:1200},vt,
                            at === undefined ? {} : {awaitingData:()=>vt.now<at});
        return vt.now;
      }
      (async()=>{
        assert.equal(await ready(),700);
        assert.equal(await ready(0),700);
        assert.equal(await ready(1300),1900);
        assert.equal(await ready(Infinity),3100);
      })().catch(e=>{console.error(e);process.exitCode=1;});
    """], cwd=skill_root, check=True)
