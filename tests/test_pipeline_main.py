"""main.py: the parts that can be checked without a browser or a running frontend."""

import json
import subprocess
import sys
from pathlib import Path

MAIN = Path(__file__).resolve().parents[1] / "main.py"


def run(*argv):
    return subprocess.run([sys.executable, str(MAIN), *argv], capture_output=True, text=True)


def project(tmp_path, body: bytes):
    src = tmp_path / "proj" / "src"
    src.mkdir(parents=True)
    (src / "page.vue").write_bytes(body)
    cfg = tmp_path / "project.json"
    cfg.write_text(json.dumps({"root": "proj", "base": "http://127.0.0.1:9/#", "pages": {"/page": "src/page.vue"}}), encoding="utf-8")
    return cfg, src / "page.vue"


def test_restore_removes_only_the_marks_and_keeps_line_endings(tmp_path):
    original = b'<template>\r\n  <div v-if="a">\xe4\xb8\xad\xe6\x96\x87</div>\r\n  <span class="x" v-else>b</span>\r\n</template>\r\n'
    marked = original.replace(b'<div v-if', b'<div data-u="u1" v-if').replace(b'<span class', b'<span data-u="u2 u3" class')
    cfg, page = project(tmp_path, marked)
    r = run("restore", "--config", str(cfg))
    assert r.returncode == 0, r.stderr
    assert "1 file" in r.stdout
    assert page.read_bytes() == original


def test_restore_leaves_unmarked_files_untouched(tmp_path):
    original = b"<template>\r\n  <div>a</div>\r\n</template>\r\n"
    cfg, page = project(tmp_path, original)
    before = page.stat().st_mtime_ns
    assert run("restore", "--config", str(cfg)).returncode == 0
    assert page.read_bytes() == original and page.stat().st_mtime_ns == before


def test_status_on_a_new_folder_lists_every_step_as_pending(tmp_path):
    r = run("status", "--out", str(tmp_path / "out"))
    assert r.returncode == 0
    lines = [line for line in r.stdout.splitlines() if line.strip()]
    assert len(lines) == 10 and all(line.startswith("pending") for line in lines)


def test_run_rejects_a_config_whose_page_file_is_missing(tmp_path):
    cfg, page = project(tmp_path, b"<template><div/></template>")
    page.unlink()
    r = run("run", "--config", str(cfg), "--out", str(tmp_path / "out"))
    assert r.returncode == 1
    assert "page file of /page not found" in r.stdout


def test_run_reports_a_frontend_that_does_not_answer(tmp_path):
    cfg, _ = project(tmp_path, b"<template><div/></template>")
    r = run("run", "--config", str(cfg), "--out", str(tmp_path / "out"), "--skip-llm")
    assert r.returncode == 1
    assert "does not answer" in r.stdout or "node modules" in r.stdout
