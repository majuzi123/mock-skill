from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import build_run


def test_scanner_reruns_are_byte_identical(tmp_path: Path) -> None:
    root = build_run(tmp_path)
    scanner = root / "preview/tmp/preview_scanner.py"
    for mode in ("routes", "branches", "clickmap", "navgraph", "fields", "branch-eval"):
        outputs = []
        for name in ("a", "b"):
            out = tmp_path / f"{mode}-{name}.json"
            env = dict(os.environ, PROJECT_ROOT=str(root), JSON_OUT=str(out))
            proc = subprocess.run([sys.executable, str(scanner), mode, "--root", str(root)],
                                  cwd=root, env=env, capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr
            outputs.append(out.read_bytes())
        assert outputs[0] == outputs[1], mode
        data = json.loads(outputs[0])
        assert data["scanner"].strip()


def test_inventory_ids_are_stable(tmp_path: Path) -> None:
    root = build_run(tmp_path)
    first = json.loads((root / "preview/run/02-inventory/branches.json").read_text(encoding="utf-8"))
    second = json.loads((root / "preview/run/02-inventory/branches.json").read_text(encoding="utf-8"))
    assert [b["id"] for b in first["branches"]] == [b["id"] for b in second["branches"]]


def test_quoted_expressions_survive(tmp_path: Path) -> None:
    root = tmp_path / "quoted"
    (root / "src/pages").mkdir(parents=True)
    (root / "src/pages/ws.vue").write_text(
        '<template><div v-if="protocol === \'ws\'">ws</div>'
        '<button @click="go(\'x\')">go</button></template>\n',
        encoding="utf-8")
    skill_scripts = Path(__file__).resolve().parents[1] / "scripts"
    for mode, key in (("branches", "branches"), ("clickmap", "items")):
        out = tmp_path / f"{mode}.json"
        env = dict(os.environ, PROJECT_ROOT=str(root), JSON_OUT=str(out))
        proc = subprocess.run([sys.executable, str(skill_scripts / "preview_scanner.py"), mode,
                               "--root", str(root)], cwd=root, env=env, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        data = json.loads(out.read_text(encoding="utf-8"))
        if mode == "branches":
            assert any(row["expr"] == "protocol === 'ws'" for row in data[key])
        else:
            assert any(row.get("handler") == "go" for row in data[key])
