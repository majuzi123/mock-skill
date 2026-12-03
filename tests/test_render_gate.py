from __future__ import annotations

import json
import sys
from pathlib import Path

from conftest import audit, load_json, plan, run, write_json


def test_plan_and_audit_pass(run_root: Path) -> None:
    p = plan(run_root)
    assert p.returncode == 0, p.stdout
    a = audit(run_root)
    assert a.returncode == 0, a.stdout
    result = load_json(run_root / "preview/run/AUDIT.json")
    assert result["ok"] is True
    assert all(c["ok"] for c in result["checks"])


def test_audit_is_deterministic(run_root: Path) -> None:
    assert audit(run_root).returncode == 0
    first = load_json(run_root / "preview/run/AUDIT.json")["bodySha256"]
    assert audit(run_root).returncode == 0
    second = load_json(run_root / "preview/run/AUDIT.json")["bodySha256"]
    assert first == second
    assert len(first) == 64


def test_audit_rescan_passes(run_root: Path) -> None:
    proc = audit(run_root, "--final", "--rescan")
    assert proc.returncode == 0, proc.stdout


def test_readiness_without_browser(run_root: Path, skill_root: Path) -> None:
    proc = run([sys.executable, str(skill_root / "scripts/check_readiness.py"),
                "--root", str(run_root), "--skip-browser"], run_root)
    assert proc.returncode == 0, proc.stdout
    env = load_json(run_root / "preview/run/01-env.json")
    assert env["playwrightOk"] is True
    assert any(c["id"].startswith("file:") for c in env["checks"])


def test_toolchain_layout_matches_consumers(run_root: Path) -> None:
    assert (run_root / "preview/tmp/shot.js").is_file()
    assert (run_root / "preview/tmp/tools/gate.js").is_file()
    assert (run_root / "preview/tmp/tools/_lib.js").is_file()
    assert (run_root / "preview/tmp/tools/render.js").is_file()


def test_build_plan_writes_plan(run_root: Path, skill_root: Path) -> None:
    proc = run([sys.executable, str(skill_root / "scripts/build_plan.py"), "--root", str(run_root)], run_root)
    assert proc.returncode == 0, proc.stdout
    plan_md = (run_root / "preview/PLAN.md").read_text(encoding="utf-8")
    assert "src/views/home" in plan_md
    assert "页面与预估" in plan_md


def test_scope_device_gate_rejects(run_root: Path) -> None:
    scope_path = run_root / "preview/run/00-scope.json"
    scope = load_json(scope_path)
    scope["device"] = "tablet"
    write_json(scope_path, scope)
    proc = audit(run_root)
    assert proc.returncode != 0
    assert any(c["id"] == "scope-device" and not c["ok"] for c in load_json(run_root / "preview/run/AUDIT.json")["checks"])


def test_branch_eval_coverage_gate_rejects(run_root: Path) -> None:
    path = run_root / "preview/run/02-inventory/branch-eval.json"
    write_json(path, {"scanner": "fixture", "results": []})
    proc = plan(run_root)
    assert proc.returncode != 0
    assert "branch-eval" in proc.stdout


def test_render_scene_tool_is_copied(run_root: Path) -> None:
    tool = run_root / "preview/tmp/tools/render-scene.js"
    assert tool.is_file()
    proc = run(["node", "--check", str(tool)], run_root)
    assert proc.returncode == 0, proc.stdout


def test_human_facing_reports_are_chinese(run_root: Path, skill_root: Path) -> None:
    packet = (run_root / "preview/run/ai-review-packet.md").read_text(encoding="utf-8")
    review = (run_root / "preview/run/interaction-path-review.html").read_text(encoding="utf-8")
    assert "# AI 审查包" in packet
    assert "<title>交互路径审查</title>" in review

    proc = run([sys.executable, str(skill_root / "scripts/human_report.py"),
                "--root", str(run_root)], run_root)
    assert proc.returncode == 0, proc.stdout
    report = (run_root / "preview/run/human-report.md").read_text(encoding="utf-8")
    assert "# H5 交互走查报告" in report
    assert "## 发现" in report
