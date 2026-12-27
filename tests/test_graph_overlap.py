import json
import subprocess
import threading
from types import SimpleNamespace

import pytest


def test_static_graph_uses_completed_runtime_reports(skill_root, tmp_path):
    page = tmp_path / "src/P.vue"
    page.parent.mkdir()
    page.write_text("""<template>
<button @click="shown=true">Open</button>
<div v-if="shown">Details</div>
</template>
<script setup>import {ref} from 'vue'; const shown=ref(false)</script>""")
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps(dict(units=[dict(id="u1", kind="branch", file="src/P.vue",
        line=3, endLine=3, tag="div", condition="shown", text="", parent=None, observable="marked")],
        buttons=[], selections=[], tabs=[])))
    baseline, data, static = [tmp_path / k for k in ("baseline", "data", "static")]
    def command(*extra, route="/p", check=True):
        return subprocess.run(["node", skill_root/"tools/block-graph.js", "--root", tmp_path,
            "--pages", json.dumps({route: "src/P.vue"}), "--inventory", inventory, *extra],
            check=check, capture_output=True, text=True)
    command("--prepare", static)
    assert static.exists() and not baseline.exists()
    baseline.write_text('[{"route":"/p","baselineUnits":["u0"]}]')
    data.write_text('[{"route":"/p","candidates":[{"id":"x","units":["u1"]}]}]')
    def run(name, *args):
        state = tmp_path / name
        out = tmp_path / (name + "-paths")
        command("--state", state, "--out", out, "--baseline", baseline, "--data", data, *args)
        return json.loads(state.read_text()), json.loads(out.read_text())
    actual = run("parallel", "--prepared", static)
    assert actual == run("serial")
    assert actual[0]["pages"]["/p"]["dataShown"] == ["u1"]
    assert actual[0]["pages"]["/p"]["baseline"] == ["u0"]
    bad = command("--prepared", static, "--baseline", baseline, route="/other", check=False)
    assert bad.returncode and "does not match" in bad.stderr


@pytest.mark.parametrize("changed", [False, True])
def test_graph_overlap_waits_and_rechecks_source(skill_root, tmp_path, monkeypatch, changed):
    monkeypatch.syspath_prepend(str(skill_root))
    from main import Pipeline
    pipe = Pipeline.__new__(Pipeline)
    pipe.args = SimpleNamespace(overlap_graph=True, click_depth=1, max_clicks=2)
    pipe.root = pipe.cache_root = pipe.runs = pipe.rec = tmp_path
    pipe.flow = pipe.inv = pipe.cand_fields = tmp_path / "input"
    pipe.pages_json = "{}"
    pipe.cand_clicks, pipe.blocks = tmp_path / "clicks.json", tmp_path / "blocks.json"
    src = tmp_path / "src"
    src.mkdir()
    started, ready = threading.Event(), threading.Event()
    def render():
        assert started.wait(5)
        if changed:
            (src / "P.vue").write_text("new content")
        ready.set()
    def node(step, tool, *args):
        if "--prepare" in args:
            started.set()
            assert ready.wait(5)
            args[args.index("--prepare") + 1].write_text("{}")
        else:
            assert ("--prepared" in args) == (not changed)
            if not changed:
                assert args[args.index("--prepared") + 1].exists()
            raise RuntimeError("graph consumed")
    pipe.node = node
    pipe.render_data = render
    with pytest.raises(RuntimeError, match="graph consumed"):
        pipe.step_render_checklist()


@pytest.mark.parametrize("unit,stable,changed,delay,expected", [
    ("u1", True, False, None, []), ("u1", True, False, "3", [3]),
    ("u2", True, False, None, [8]), ("u1", False, False, None, [8]),
    ("u1", True, True, None, [8]), ("unknown", True, False, None, [8]),
])
def test_reload_wait_when_marks_are_current(skill_root, tmp_path, monkeypatch, unit, stable, changed, delay, expected):
    monkeypatch.syspath_prepend(str(skill_root))
    import main
    pipe = main.Pipeline.__new__(main.Pipeline)
    pipe.root = pipe.cache_root = pipe.rec = tmp_path
    pipe.args = SimpleNamespace(risk_driven=True, reload_wait=delay)
    pipe.pages = {"/p": "src/P.vue"}
    pipe.pages_json = json.dumps(pipe.pages)
    pipe.points = tmp_path / "points"
    pipe.inv = tmp_path / "inventory"
    pipe.inv.write_text(json.dumps({"units": [{"id":"u1","kind":"branch"},{"id":"u2","kind":"message"}]}))
    (tmp_path / "src").mkdir()
    src = tmp_path / "src/P.vue"
    src.write_text('<div data-u="u1"/>')
    (tmp_path / "report.json").write_text(json.dumps([dict(route="/p", finalUrl="http://test/p",
        seeds=[{}], baselineUnits=[unit], stable=stable)]))
    pipe.node = pipe.explore = lambda *a, **kw: None
    sleeps = []
    monkeypatch.setattr(main.time, "sleep", sleeps.append)
    pipe.step_record()
    if changed:
        src.write_text(src.read_text()+"<!--changed-->")
    pipe.step_inventory()
    assert sleeps == expected


@pytest.mark.parametrize("marked,legacy,stop,reuse,expected", [
    (True, False, None, True, True),
    (True, False, "render-checklist", True, True),
    (True, False, "links", True, False),
    (True, True, None, True, False),
    (False, False, None, True, False),
    (True, False, None, False, False),
])
def test_verified_recording_scope(skill_root, tmp_path, monkeypatch, marked, legacy, stop, reuse, expected):
    monkeypatch.syspath_prepend(str(skill_root))
    import main
    pipe = main.Pipeline.__new__(main.Pipeline)
    pipe.root = pipe.cache_root = pipe.rec = tmp_path
    pipe.args = SimpleNamespace(risk_driven=True, legacy=legacy, to_step=stop, reuse_baseline=reuse)
    pipe.pages = {"/p": "src/P.vue"}
    pipe.inv = tmp_path / "inv.json"
    pipe.marked_files = lambda: ["src/P.vue"] if marked else []
    def node(step, tool, *args):
        assert tool == "content-inventory.js" and "--verify-marked" in args
        pipe.inv.write_text('{"units":[{"id":"u1"}]}')
    pipe.node = node
    flags = []
    pipe.explore = lambda *a, **kw: flags.append(kw["marked"])
    (tmp_path / "report.json").write_text(json.dumps([dict(route="/p", finalUrl="http://test/p",
        seeds=[{}], baselineUnits=["u1"], stable=True)]))
    pipe.step_record()
    assert flags == [expected]
