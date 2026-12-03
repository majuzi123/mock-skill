from __future__ import annotations

import json
import sys
from pathlib import Path

from conftest import load_json, run, write_json


def invoke(root: Path, skill_root: Path) -> int:
    return run([sys.executable, str(skill_root / "scripts/check_live_fidelity.py"),
                "--root", str(root)], root).returncode


def test_live_record_passes(run_root: Path, skill_root: Path) -> None:
    assert invoke(run_root, skill_root) == 0
    report = load_json(run_root / "preview/run/fidelity-report.json")
    assert report["ok"] is True
    assert report["synthetic"] == 0


def test_missing_record_fails(run_root: Path, skill_root: Path) -> None:
    (run_root / "preview/run/live-calibration.json").unlink()
    assert invoke(run_root, skill_root) == 1
    report = load_json(run_root / "preview/run/fidelity-report.json")
    assert report["ok"] is False


def test_synthetic_ratio_over_20_percent_fails(run_root: Path, skill_root: Path) -> None:
    write_json(run_root / "preview/run/live-calibration.json", {"pages": [{
        "page": "src/views/home", "fixtureSource": "synthetic",
        "waiver": {"reason": "no-live-access", "evidence": ["preview/run/live-evidence/home.png"]},
        "fidelity": {"structure": 0.98, "data": 0.90, "visual": 0.85},
    }]})
    assert invoke(run_root, skill_root) == 1
    report = load_json(run_root / "preview/run/fidelity-report.json")
    assert any("synthetic ratio" in e["error"] for e in report["errors"])


def test_low_fidelity_fails(run_root: Path, skill_root: Path) -> None:
    cal = load_json(run_root / "preview/run/live-calibration.json")
    cal["pages"][0]["fidelity"]["visual"] = 0.5
    write_json(run_root / "preview/run/live-calibration.json", cal)
    assert invoke(run_root, skill_root) == 1
