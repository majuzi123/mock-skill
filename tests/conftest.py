"""Shared fixture: a tiny but complete one-page run used by the gate tests."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_ROOT / "scripts"

sys.path.insert(0, str(SKILL_ROOT))
from scripts.project_temp import configure_temp

configure_temp()


def tiny_png() -> bytes:
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), (240, 240, 240)).save(buffer, format="PNG")
    return buffer.getvalue()


TINY_PNG = tiny_png()

ROUTER = """\
import { createRouter, createWebHistory } from 'vue-router'
const routes = [
  { path: '/home', component: () => import('@/views/home.vue') },
]
export default createRouter({ history: createWebHistory(), routes })
"""

HOME_VUE = """\
<template>
  <div class="page">
    <div v-if="items.length === 0">空列表</div>
    <ul v-else><li v-for="item in items">{{ item.name }}</li></ul>
    <button @click="openHelp">帮助</button>
    <a href="https://example.com/help">外部帮助</a>
  </div>
</template>
<script setup>
const items = []
function openHelp() {}
</script>
"""


def run(cmd: list[str], cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, env=env)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_json(path: Path, data) -> Path:
    return write(path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(root: Path, *extra: str) -> subprocess.CompletedProcess:
    return run(["node", str(root / "preview/tmp/tools/gate.js"), "audit", "--root", str(root), *extra], root)


def plan(root: Path) -> subprocess.CompletedProcess:
    return run(["node", str(root / "preview/tmp/tools/gate.js"), "plan", "--root", str(root)], root)


def build_run(tmp_path: Path) -> Path:
    root = tmp_path / "frontend"
    write(root / "src/router/index.js", ROUTER)
    write(root / "src/views/home.vue", HOME_VUE)
    write_json(root / "package.json", {"name": "fixture", "private": True, "dependencies": {}})

    assert run([sys.executable, str(SCRIPTS / "init_run.py"), "--root", str(root),
                "--pages", "src/views/home"], root).returncode == 0
    scope_path = root / "preview/run/00-scope.json"
    scope = load_json(scope_path)
    scope["diagrams"] = {"asked": True, "edge": False, "flow": False, "sitemap": False}
    write_json(scope_path, scope)
    assert run([sys.executable, str(SCRIPTS / "bootstrap_preview.py"), "--root", str(root)], root).returncode == 0
    assert run([sys.executable, str(SCRIPTS / "check_readiness.py"), "--root", str(root),
                "--skip-browser"], root).returncode == 0

    inv = root / "preview/run/02-inventory"
    branches = load_json(inv / "branches.json")["branches"]
    clicks = load_json(inv / "clickmap.json")["items"]
    branch_ids = [b["id"] for b in branches]
    external = next(i["id"] for i in clicks if i["kind"] == "external")
    unrecognized = next(i["id"] for i in clicks if i["kind"] == "unrecognized")

    write_json(root / "preview/specs/src/views/home.json", {
        "page": "src/views/home",
        "estimate": {"expected": {"main": 1, "edge": 0}},
        "scenarios": [{
            "id": "正常态", "tier": "main", "device": "pc",
            "covers": branch_ids, "feeds": [],
        }],
        "blocked": [],
        "exits": [{"id": external, "target": "https://example.com/help"}],
        "resolved": [{"id": unrecognized, "verdict": "custom-event"}],
    })
    write_json(root / "preview/run/sources/src/views/home.json", {
        "scenes": [{"sceneId": "正常态", "texts": [
            {"text": "空列表", "from": "src/views/home.vue:3"},
            {"text": "帮助", "from": "src/views/home.vue:5"},
        ]}],
    })
    eval_out = root / "preview/run/02-inventory/branch-eval.json"
    subprocess.run([sys.executable, str(root / "preview/tmp/preview_scanner.py"), "branch-eval",
                    "--root", str(root)], cwd=root, check=True,
                   env=dict(os.environ, PROJECT_ROOT=str(root), JSON_OUT=str(eval_out)),
                   stdout=subprocess.DEVNULL)
    write(root / "preview/snapshots/home--正常态.html", """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>home</title></head>
<body><div id="app"><div class="page"><div>空列表</div>
<button>帮助</button><a href="#">外部帮助</a></div></div></body></html>
""")
    write(root / "preview/pages/home--正常态.png", "")
    (root / "preview/pages/home--正常态.png").write_bytes(TINY_PNG)
    write(root / "preview/run/live-evidence/home.png", "")
    (root / "preview/run/live-evidence/home.png").write_bytes(TINY_PNG)
    write_json(root / "preview/run/live-calibration.json", {"pages": [{
        "page": "src/views/home", "fixtureSource": "live",
        "liveUrl": "https://example.test/home", "capturedAt": "2026-01-15T08:00:00+08:00",
        "dataFingerprint": "sha256:fixture", "sanitized": True,
        "evidence": ["preview/run/live-evidence/home.png"],
        "counts": {"liveRows": 0, "localRows": 0, "liveColumns": 2, "localColumns": 2},
        "fidelity": {"structure": 0.98, "data": 0.90, "visual": 0.85},
    }]})
    write_json(root / "preview/run/01-env.json", {
        "playwrightOk": True, "buildFresh": True,
        "allowedFonts": ["Noto Sans SC"],
        "samples": [{"selector": "body", "fonts": ["Noto Sans SC"]}],
    })

    assert run([sys.executable, str(SCRIPTS / "build_plan.py"), "--root", str(root)], root).returncode == 0

    for script in ("build_review.py", "review_method.py", "ai_inputs.py"):
        proc = run([sys.executable, str(SCRIPTS / script), "--root", str(root)], root)
        assert proc.returncode == 0, f"{script}: {proc.stdout}"
    submit_review_results(root)
    for script in ("audit_component_layout.py", "audit_interaction_logic.py",
                   "check_style_deps.py", "check_reproduction_gate.py"):
        proc = run([sys.executable, str(SCRIPTS / script), "--root", str(root)], root)
        assert proc.returncode == 0, f"{script}: {proc.stdout}"
    return root


def submit_review_results(root: Path) -> None:
    """给每个 transition packet 写一份全 pass 的审查结果，走正式 submit 校验。"""
    run_dir = root / "preview/run"
    results_dir = run_dir / "transition-results"
    for packet_path in sorted((run_dir / "transition-packets").glob("*.json")):
        packet = load_json(packet_path)
        result = {
            "transitionId": packet["transitionId"],
            "verdict": "pass",
            "imagesInspected": list(packet.get("imagesToInspect") or []),
            "ruleResults": [
                {"ruleId": rule_id, "status": "pass", "observation": "测试夹具：未发现该规则相关问题"}
                for rule_id in packet.get("reviewRules") or []
            ],
            "findings": [],
        }
        result_path = results_dir / f"{packet['transitionId']}.json"
        write_json(result_path, result)
        proc = run([sys.executable, str(SCRIPTS / "review_queue.py"), "submit",
                    str(result_path), "--root", str(root)], root)
        assert proc.returncode == 0, f"review_queue: {proc.stdout}"


@pytest.fixture()
def run_root(tmp_path: Path) -> Path:
    return build_run(tmp_path)


@pytest.fixture()
def skill_root() -> Path:
    return SKILL_ROOT


@pytest.fixture()
def scripts() -> Path:
    return SCRIPTS
