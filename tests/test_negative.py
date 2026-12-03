from __future__ import annotations

import json
import sys
from pathlib import Path

from conftest import audit, load_json, plan, run, write_json


def audit_fails(root: Path) -> bool:
    return audit(root).returncode != 0


def test_delete_main_png_fails(run_root: Path) -> None:
    (run_root / "preview/pages/home--正常态.png").unlink()
    assert audit_fails(run_root)


def test_remove_branch_coverage_fails(run_root: Path) -> None:
    spec_path = run_root / "preview/specs/src/views/home.json"
    spec = load_json(spec_path)
    spec["scenarios"][0]["covers"] = []
    write_json(spec_path, spec)
    assert plan(run_root).returncode != 0
    assert audit_fails(run_root)


def test_remove_external_exit_fails(run_root: Path) -> None:
    spec_path = run_root / "preview/specs/src/views/home.json"
    spec = load_json(spec_path)
    spec["exits"] = []
    write_json(spec_path, spec)
    assert audit_fails(run_root)


def test_external_resource_in_snapshot_fails(run_root: Path) -> None:
    path = run_root / "preview/snapshots/home--正常态.html"
    path.write_text(path.read_text(encoding="utf-8") + '<img src="https://example.com/x.png" width="1" height="1">\n', encoding="utf-8")
    assert audit_fails(run_root)


def test_script_back_in_snapshot_fails(run_root: Path) -> None:
    path = run_root / "preview/snapshots/home--正常态.html"
    path.write_text(path.read_text(encoding="utf-8") + "<script>1</script>\n", encoding="utf-8")
    assert audit_fails(run_root)


def test_failed_assertion_fails(run_root: Path) -> None:
    spec_path = run_root / "preview/specs/src/views/home.json"
    spec = load_json(spec_path)
    spec["scenarios"][0]["actions"] = [{"type": "click", "selector": "button"}]
    write_json(spec_path, spec)
    write_json(run_root / "preview/run/assertions/src/views/home.json",
               {"scenes": [{"id": "正常态", "ok": False}]})
    assert audit_fails(run_root)


def test_songti_font_fails(run_root: Path) -> None:
    write_json(run_root / "preview/run/01-env.json", {
        "playwrightOk": True, "buildFresh": True,
        "allowedFonts": ["Noto Sans SC"],
        "samples": [{"selector": "body", "fonts": ["Songti SC"]}],
    })
    assert audit_fails(run_root)


def test_livecheck_status_only_fails(run_root: Path, skill_root: Path) -> None:
    write_json(run_root / "preview/run/ai-findings.json", {"findings": [{
        "id": "AI-TR-0001-01", "transitionId": "TR-0001", "pageId": "src/views/home",
        "ruleId": "UX-05", "title": "t", "liveCheck": {"status": "confirmed"}}]})
    proc = run([sys.executable, str(skill_root / "scripts/check_reproduction_gate.py"),
                "--root", str(run_root)], run_root)
    assert proc.returncode == 1


def test_packet_negative_guards(run_root: Path, skill_root: Path, tmp_path: Path) -> None:
    for script in ("build_review.py", "review_method.py"):
        assert run([sys.executable, str(skill_root / "scripts" / script),
                    "--root", str(run_root)], run_root).returncode == 0
    packet = load_json(sorted((run_root / "preview/run/transition-packets").glob("*.json"))[0])
    base = {
        "transitionId": packet["transitionId"], "verdict": "pass",
        "imagesInspected": list(packet["imagesToInspect"]),
        "ruleResults": [{"ruleId": r, "status": "pass", "observation": "检查通过"}
                        for r in packet["reviewRules"]],
        "findings": [],
    }
    cases = {}
    missing_image = json.loads(json.dumps(base))
    missing_image["imagesInspected"] = missing_image["imagesInspected"][:-1]
    cases["missing-image"] = missing_image
    missing_rule = json.loads(json.dumps(base))
    missing_rule["ruleResults"] = missing_rule["ruleResults"][:-1]
    cases["missing-rule"] = missing_rule
    proven = json.loads(json.dumps(base))
    proven["verdict"] = "finding"
    proven["findings"] = [{"ruleId": "UX-05", "severity": "major", "confidence": "proven",
                           "evidence": ["src/views/home.vue:3"]}]
    cases["proven-source-only"] = proven

    for name, result in cases.items():
        path = tmp_path / f"{name}.json"
        write_json(path, result)
        proc = run([sys.executable, str(skill_root / "scripts/review_queue.py"),
                    "submit", str(path), "--root", str(run_root)], run_root)
        assert proc.returncode == 1, name
