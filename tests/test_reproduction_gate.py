from __future__ import annotations

import sys
from pathlib import Path

from conftest import load_json, run, write_json


def gate(root: Path, skill_root: Path) -> int:
    return run([sys.executable, str(skill_root / "scripts/check_reproduction_gate.py"),
                "--root", str(root)], root).returncode


def finding(status, **kwargs):
    live = {"status": status}
    live.update(kwargs)
    return {"id": "AI-TR-0001-01", "transitionId": "TR-0001", "pageId": "src/views/home",
            "ruleId": "UX-05", "title": "t", "liveCheck": live}


def test_confirmed_complete_passes(run_root: Path, skill_root: Path) -> None:
    write_json(run_root / "preview/run/ai-findings.json", {"findings": [finding(
        "confirmed", environment="test", environmentName="fixture",
        url="https://example.test", build="v1", steps=["open"],
        expected="a", actual="b", reproducedAt="2026-01-15T08:00:00+08:00",
        evidence=["pages/home--正常态.png"])]})
    assert gate(run_root, skill_root) == 0
    assert load_json(run_root / "preview/run/reproduction-gate.json")["ok"] is True


def test_confirmed_missing_evidence_fails(run_root: Path, skill_root: Path) -> None:
    write_json(run_root / "preview/run/ai-findings.json", {"findings": [finding("confirmed")]})
    assert gate(run_root, skill_root) == 1
    report = load_json(run_root / "preview/run/reproduction-gate.json")
    assert any("missing" in issue for issue in report["issues"])


def test_static_proven_requires_basis(run_root: Path, skill_root: Path) -> None:
    write_json(run_root / "preview/run/ai-findings.json", {"findings": [finding("static-proven")]})
    assert gate(run_root, skill_root) == 1


def test_blocked_state_is_non_zero(run_root: Path, skill_root: Path) -> None:
    write_json(run_root / "preview/run/ai-findings.json", {"findings": [finding(
        "blocked-write-authorization", reason="no write permission")]})
    assert gate(run_root, skill_root) == 2
    assert load_json(run_root / "preview/run/reproduction-gate.json")["blocked"] is True


def test_not_reproduced_is_terminal(run_root: Path, skill_root: Path) -> None:
    write_json(run_root / "preview/run/ai-findings.json", {"findings": [finding("not-reproduced")]})
    assert gate(run_root, skill_root) == 0
