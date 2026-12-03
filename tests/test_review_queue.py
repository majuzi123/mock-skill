from __future__ import annotations

import json
import sys
from pathlib import Path

from conftest import load_json, run, write_json

RULES = None


def call(script: str, root: Path, *args: str, skill_root: Path) -> int:
    return run([sys.executable, str(skill_root / "scripts" / script), "--root", str(root), *args], root).returncode


def build_review(root: Path, skill_root: Path) -> None:
    for script in ("build_review.py", "review_method.py", "enrich_review_packets.py", "ai_inputs.py"):
        proc = run([sys.executable, str(skill_root / "scripts" / script), "--root", str(root)], root)
        assert proc.returncode == 0, f"{script}: {proc.stdout}"


def make_result(packet: dict, verdict: str = "pass", with_finding: bool = False) -> dict:
    rules = packet["reviewRules"]
    results = []
    for rule_id in rules:
        if with_finding and rule_id == "UX-05":
            results.append({"ruleId": rule_id, "status": "finding",
                            "observation": "列表工具栏在空数据时被压缩，按钮组贴边"})
        else:
            results.append({"ruleId": rule_id, "status": "pass",
                            "observation": "检查通过，未发现明显问题"})
    findings = []
    if with_finding:
        findings.append({
            "ruleId": "UX-05", "severity": "major", "confidence": "proven",
            "title": "空数据时工具栏贴边", "impact": "主操作被挤压",
            "recommendation": "保留工具栏最小高度",
            "evidence": ["pages/home--正常态.png", "src/views/home.vue:5"],
        })
    return {
        "transitionId": packet["transitionId"],
        "verdict": verdict,
        "imagesInspected": list(packet["imagesToInspect"]),
        "ruleResults": results,
        "findings": findings,
    }


def submit(root: Path, skill_root: Path, tmp_path: Path, result: dict) -> int:
    path = tmp_path / f"{result['transitionId']}-{result['verdict']}.json"
    write_json(path, result)
    return run([sys.executable, str(skill_root / "scripts/review_queue.py"),
                "submit", str(path), "--root", str(root)], root).returncode


def test_review_pipeline_and_queue(run_root: Path, skill_root: Path, tmp_path: Path) -> None:
    build_review(run_root, skill_root)
    packets = sorted((run_root / "preview/run/transition-packets").glob("*.json"))
    assert packets
    packet = load_json(packets[0])
    assert packet["imagesToInspect"]

    assert call("selftest_guards.py", run_root, skill_root=skill_root) == 0

    good = make_result(packet)
    assert submit(run_root, skill_root, tmp_path, good) == 0

    short_images = make_result(packet)
    short_images["imagesInspected"] = short_images["imagesInspected"][:-1]
    assert submit(run_root, skill_root, tmp_path, short_images) == 1

    short_rules = make_result(packet)
    short_rules["ruleResults"] = short_rules["ruleResults"][:-1]
    assert submit(run_root, skill_root, tmp_path, short_rules) == 1

    source_only = make_result(packet, verdict="finding", with_finding=True)
    source_only["findings"][0]["evidence"] = ["src/views/home.vue:5"]
    assert submit(run_root, skill_root, tmp_path, source_only) == 1

    finding = make_result(packet, verdict="finding", with_finding=True)
    assert submit(run_root, skill_root, tmp_path, finding) == 0
    findings = load_json(run_root / "preview/run/ai-findings.json")["findings"]
    assert len(findings) == 1

    assert call("audit_component_layout.py", run_root, skill_root=skill_root) == 0
    assert call("audit_interaction_logic.py", run_root, skill_root=skill_root) == 0
    assert call("build_live_review_queue.py", run_root, skill_root=skill_root) == 0
    queue = load_json(run_root / "preview/run/live-review-queue.json")
    assert len(queue["items"]) == 1


def test_live_writeback_and_gates(run_root: Path, skill_root: Path, tmp_path: Path) -> None:
    build_review(run_root, skill_root)
    packet = load_json(sorted((run_root / "preview/run/transition-packets").glob("*.json"))[0])
    assert submit(run_root, skill_root, tmp_path, make_result(packet, "finding", True)) == 0

    finding = load_json(run_root / "preview/run/ai-findings.json")["findings"][0]
    obs = {
        "findingId": finding["id"],
        "liveCheck": {
            "status": "confirmed", "environment": "test", "environmentName": "fixture",
            "url": "https://example.test/home", "build": "v1",
            "steps": ["打开首页", "清空数据"], "expected": "工具栏保留",
            "actual": "工具栏贴边", "reproducedAt": "2026-01-15T08:00:00+08:00",
            "evidence": ["pages/home--正常态.png"], "writeRequired": False,
        },
    }
    obs_path = tmp_path / "obs.json"
    write_json(obs_path, obs)
    proc = run([sys.executable, str(skill_root / "scripts/apply_live_review.py"),
                "--root", str(run_root), "--input", str(obs_path)], run_root)
    assert proc.returncode == 0, proc.stdout

    assert call("check_reproduction_gate.py", run_root, skill_root=skill_root) == 0
    assert call("dedupe_findings.py", run_root, skill_root=skill_root) == 0
    assert call("human_report.py", run_root, skill_root=skill_root) == 0
    assert (run_root / "preview/run/human-report.md").is_file()

    proc = run([sys.executable, str(skill_root / "scripts/annotate_screenshot.py"),
                "--root", str(run_root), "--image", "pages/home--正常态.png",
                "--box", "0,0,1,1"], run_root)
    assert proc.returncode == 0, proc.stdout
    assert (run_root / "preview/run/annotated/home--正常态.png").is_file()

    proc = run([sys.executable, str(skill_root / "scripts/check_issue_evidence.py"),
                "--root", str(run_root), "--evidence", "pages/home--正常态.png"], run_root)
    assert proc.returncode == 0, proc.stdout


def test_style_dependency_detection(run_root: Path, skill_root: Path) -> None:
    pkg = load_json(run_root / "package.json")
    pkg["dependencies"] = {"element-plus": "^2.0.0"}
    write_json(run_root / "package.json", pkg)
    proc = run([sys.executable, str(skill_root / "scripts/check_style_deps.py"),
                "--root", str(run_root), "--strict"], run_root)
    assert proc.returncode == 1
    report = load_json(run_root / "preview/run/style-deps.json")
    assert report["missingCss"] == ["element-plus"]

    main = run_root / "src/main.js"
    main.write_text("import 'element-plus/dist/index.css'\n", encoding="utf-8")
    proc = run([sys.executable, str(skill_root / "scripts/check_style_deps.py"),
                "--root", str(run_root), "--strict"], run_root)
    assert proc.returncode == 0, proc.stdout
