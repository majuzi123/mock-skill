"""A stale process-level temp setting must not redirect browser profiles or caches."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def test_temp_root_for_tests_and_pipeline(skill_root, tmp_path):
    root = skill_root.parent / "tmp"
    assert Path(tempfile.gettempdir()) == root
    assert tmp_path.is_relative_to(root)
    # Reproduce a caller which has already resolved and cached a different directory.
    subprocess.run([sys.executable, "-c", """
import json, os, tempfile
from pathlib import Path
from types import SimpleNamespace
from main import Pipeline
root = Path.cwd().parent / 'tmp'
tempfile.gettempdir()
project = Path(os.environ['TMPDIR'])
(project / 'src').mkdir()
(project / 'src/Page.vue').write_text('<template>Hello</template>')
config = project / 'config.json'
config.write_text(json.dumps(dict(root='.', pages={'/': 'src/Page.vue'})))
p = Pipeline(SimpleNamespace(command='functions', stage='graph', config=config,
                             out=os.environ['TMPDIR'], node_modules=None))
assert p.temp_dir == root
assert all(p.env[key] == str(root) for key in ('TMPDIR', 'TMP', 'TEMP'))
with tempfile.TemporaryDirectory() as work:
    assert Path(work).parent == root
"""], cwd=skill_root, env=dict(os.environ, TMPDIR=str(tmp_path)), check=True)


def test_standalone_node_temp_root(skill_root, tmp_path):
    subprocess.run(["node", "-e", """
const assert = require('node:assert/strict');
const path = require('node:path');
const os = require('node:os');
require('./tools/project-temp');
const root = path.resolve('../tmp');
assert.equal(os.tmpdir(), root);
for (const key of ['TMPDIR', 'TMP', 'TEMP']) assert.equal(process.env[key], root);
"""], cwd=skill_root, env=dict(os.environ, TMPDIR=str(tmp_path)), check=True)
