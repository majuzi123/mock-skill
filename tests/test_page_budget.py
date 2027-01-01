import json
import sys
import pytest
from scripts import page_budget
from scripts.page_budget import supervise


def test_deadline_and_normal_exit(tmp_path):
    cmd = [sys.executable,'-c']
    assert supervise(cmd + ['pass'], tmp_path, 3) == 0
    assert supervise(cmd + ['raise SystemExit(7)'], tmp_path, 3) == 7
    assert json.loads((tmp_path/'budget.json').read_text())['status']=='incomplete'
    assert supervise(cmd + ['import time; time.sleep(15)'], tmp_path, .5) == 124
    outcome = json.loads((tmp_path/'budget.json').read_text())
    assert outcome['status']=='deadline' and outcome['elapsedSeconds'] < 1.5
    with pytest.raises(ValueError):
        supervise(cmd + ['pass'], tmp_path, 601)


def test_deadline_falls_back_when_group_signal_is_denied(monkeypatch, tmp_path):
    def deny(_pid, _signal):
        raise PermissionError("process-group signalling is restricted")

    monkeypatch.setattr(page_budget.os, "killpg", deny)
    cmd = [sys.executable, "-c", "import time; time.sleep(15)"]
    assert supervise(cmd, tmp_path, .5) == 124
    assert json.loads((tmp_path / "budget.json").read_text())["status"] == "deadline"


def test_verify_marks_without_touching_source(skill_root,tmp_path):
    import subprocess
    root = tmp_path/'project'
    src = root/'src'
    src.mkdir(parents=True)
    vue = src/'form.vue'
    vue.write_text('<template><button v-if="show" @click="save">save</button></template>')
    cmd = ['node',skill_root/'tools/content-inventory.js','--root',root,'--out',tmp_path/'inventory.json']
    subprocess.run(cmd+['--apply'],check=True)
    old = vue.read_bytes(),vue.stat().st_mtime_ns
    subprocess.run(cmd+['--verify-marked'],check=True)
    assert old == (vue.read_bytes(),vue.stat().st_mtime_ns)
    vue.write_bytes(old[0].replace(b'data-uxb="b1"',b'data-uxb="b7"'))
    assert subprocess.run(cmd+['--verify-marked']).returncode != 0
    assert b'data-uxb="b7"' in vue.read_bytes()


def test_component_branch_marker_is_mirrored_on_child_dom(skill_root, tmp_path):
    import subprocess
    root = tmp_path / "project"
    src = root / "src"
    src.mkdir(parents=True)
    vue = src / "Pagination.vue"
    vue.write_text(
        '<template><el-scrollbar v-if="!compact"><div class="pagination">content</div></el-scrollbar></template>',
        encoding="utf-8",
    )
    cmd = ["node", skill_root / "tools/content-inventory.js", "--root", root, "--out", tmp_path / "inventory.json"]
    subprocess.run(cmd + ["--apply"], check=True)
    marked = vue.read_text(encoding="utf-8")
    assert '<el-scrollbar data-u="u1" v-if="!compact">' in marked
    assert '<div data-u="u1" class="pagination">' in marked
