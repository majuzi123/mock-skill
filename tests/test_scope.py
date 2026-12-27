from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from _lib import compute_page_keys  # noqa: E402

from conftest import build_run, run, write_json  # noqa: E402


def test_page_keys_disambiguate() -> None:
    keys = compute_page_keys([
        "src/views/order/list",
        "src/views/user/list",
        "src/views/home/index",
        "src/views/settings/settings",
    ])
    assert keys["src/views/order/list"] == "order-list"
    assert keys["src/views/user/list"] == "user-list"
    assert keys["src/views/home/index"] == "home-index"
    assert keys["src/views/settings/settings"] == "settings"


def test_init_writes_scope_and_ledger(tmp_path: Path, skill_root: Path) -> None:
    root = tmp_path / "frontend"
    (root / "src/router").mkdir(parents=True)
    (root / "src/router/index.js").write_text("", encoding="utf-8")
    proc = run([sys.executable, "scripts/init_run.py", "--root", str(root),
                "--pages", "src/views/home"], skill_root)
    assert proc.returncode == 0, proc.stdout
    import json
    scope = json.loads((root / "preview/run/00-scope.json").read_text(encoding="utf-8"))
    assert scope["pages"] == ["src/views/home"]
    assert scope["pageKeys"] == {"src/views/home": "home"}
    assert set(scope["rescan"]) == {"routes", "branches", "clickmap", "navgraph", "fields", "branchEval"}


def test_update_stage_refuses_skip(run_root: Path, skill_root: Path) -> None:
    scripts = skill_root / "scripts"
    proc = run([sys.executable, str(scripts / "update_stage.py"), "--root", str(run_root),
                "--stage", "S2", "--status", "passed"], run_root)
    assert proc.returncode != 0
    assert "cannot skip" in proc.stdout


def test_validate_run_accepts_clean_ledger(run_root: Path, skill_root: Path) -> None:
    proc = run([sys.executable, str(skill_root / "scripts/validate_run.py"), "--root", str(run_root)], run_root)
    assert proc.returncode == 0, proc.stdout


def test_init_both_device_declares_both_viewports(tmp_path: Path, skill_root: Path) -> None:
    root = tmp_path / "frontend"
    root.mkdir(parents=True)
    proc = run([sys.executable, "scripts/init_run.py", "--root", str(root),
                "--pages", "src/views/home", "--device", "both"], skill_root)
    assert proc.returncode == 0, proc.stdout
    import json
    scope = json.loads((root / "preview/run/00-scope.json").read_text(encoding="utf-8"))
    assert scope["viewports"]["pc"]["width"] > 0
    assert scope["viewports"]["mobile"]["width"] == 390
